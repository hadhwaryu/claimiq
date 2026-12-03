"""Synthetic business records and deterministic insurance rules."""

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

LABEL = "SYNTHETIC — ENGINEERING DEMONSTRATION ONLY"
REVIEW_STATUSES = {
    "approve": "approved",
    "reject": "rejected",
    "request_information": "information_requested",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS policies (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    submission TEXT UNIQUE NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    claim_id TEXT REFERENCES claims(id),
    policy_id TEXT REFERENCES policies(id),
    payload TEXT NOT NULL,
    CHECK (claim_id IS NULL OR policy_id IS NULL)
);
CREATE TABLE IF NOT EXISTS analyses (
    claim_id TEXT PRIMARY KEY REFERENCES claims(id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    claim_id TEXT PRIMARY KEY REFERENCES analyses(claim_id),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settlements (
    claim_id TEXT PRIMARY KEY REFERENCES reviews(claim_id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_claim_idx ON documents(claim_id);
CREATE INDEX IF NOT EXISTS documents_policy_idx ON documents(policy_id);
CREATE TABLE IF NOT EXISTS audit (
    sequence INTEGER PRIMARY KEY,
    claim_id TEXT NOT NULL REFERENCES claims(id),
    operation_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    event TEXT NOT NULL,
    details TEXT NOT NULL,
    UNIQUE (claim_id, operation_id)
);
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    """SQLite is authoritative for the demo. Each write owns its transaction."""

    def __init__(self, root=None):
        self.root = Path(root or os.getenv("CLAIMIQ_DATA", "data")).resolve()
        self.database = self.root / "claimiq.sqlite3"

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.database, timeout=10)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            yield connection

    def initialize(self, claims, policies, documents):
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            connection.executemany(
                "INSERT OR IGNORE INTO policies VALUES (?, ?)",
                [(item["id"], encode(item)) for item in policies],
            )
            connection.executemany(
                "INSERT OR IGNORE INTO claims VALUES (?, ?, ?)",
                [(item["id"], item["submission_id"], encode(item)) for item in claims],
            )
            connection.executemany(
                "INSERT OR IGNORE INTO documents VALUES (?, ?, ?, ?)",
                [
                    (item["id"], item.get("claim_id"), item.get("policy_id"), encode(item))
                    for item in documents
                ],
            )

    def _one(self, sql, value):
        with self.connect() as connection:
            row = connection.execute(sql, (value,)).fetchone()
        return json.loads(row[0]) if row else None

    def _many(self, sql, parameters=()):
        with self.connect() as connection:
            return [json.loads(row[0]) for row in connection.execute(sql, parameters)]

    _CLAIM_STATUS = """
        SELECT json_set(c.payload, '$.status', CASE json_extract(r.payload, '$.decision')
            WHEN 'approve' THEN 'approved'
            WHEN 'reject' THEN 'rejected'
            WHEN 'request_information' THEN 'information_requested'
            ELSE CASE WHEN a.claim_id IS NULL THEN 'submitted' ELSE 'awaiting_review' END
        END)
        FROM claims c
        LEFT JOIN analyses a ON a.claim_id = c.id
        LEFT JOIN reviews r ON r.claim_id = c.id
    """

    def list_claims(self):
        return self._many(self._CLAIM_STATUS + " ORDER BY c.id")

    def claim(self, claim_id):
        return self._one(self._CLAIM_STATUS + " WHERE c.id = ?", claim_id)

    def create_claim(self, payload, submission_id):
        """Register a synthetic submission, returning the original ID on exact retry."""
        if not isinstance(submission_id, str) or not 1 <= len(submission_id) <= 80:
            raise ValueError("A submission identifier of 1–80 characters is required")
        required = {"id", "policy_id", "vehicle_id", "loss_type", "loss_date", "description"}
        if not required <= payload.keys():
            raise ValueError("Submission is missing required fields")
        if any(not isinstance(payload[key], str) or not 1 <= len(payload[key]) <= 2000
               for key in required - {"policy_id"}):
            raise ValueError("Submission fields must be bounded, nonempty strings")
        if payload["policy_id"] is not None and not isinstance(payload["policy_id"], str):
            raise ValueError("Policy identifier must be a string or null")
        date.fromisoformat(payload["loss_date"])
        body = {key: payload[key] for key in required}
        body.update({
            "estimate_cents": None,
            "submission_id": submission_id,
            "scenario": "New synthetic submission",
            "label": LABEL,
        })
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute(
                "SELECT payload FROM claims WHERE submission = ?", (submission_id,)
            ).fetchone()
            if prior:
                previous = json.loads(prior[0])
                if body != previous:
                    raise ValueError("Submission identifier already exists with different data")
                return previous
            try:
                connection.execute(
                    "INSERT INTO claims VALUES (?, ?, ?)",
                    (body["id"], submission_id, encode(body)),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Claim identifier already exists") from exc
            self._audit(connection, body["id"], "claim_created", {}, f"create:{submission_id}")
        return body

    def policy(self, policy_id):
        return self._one("SELECT payload FROM policies WHERE id = ?", policy_id)

    def documents(self, claim_id):
        return self._many("SELECT payload FROM documents WHERE claim_id = ? ORDER BY id", (claim_id,))

    def policy_documents(self, policy_id):
        return self._many("SELECT payload FROM documents WHERE policy_id = ? ORDER BY id", (policy_id,))

    def guidelines(self):
        return self._many("SELECT payload FROM documents WHERE claim_id IS NULL AND policy_id IS NULL ORDER BY id")

    def document_path(self, doc):
        directory = self.root / "documents"
        filename = doc["filename"]
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError("Invalid document filename")
        path = (directory / filename).resolve()
        if path.parent != directory or not path.is_file():
            raise ValueError("Document is unavailable")
        return path

    def rules(self, claim_id):
        claim = self.claim(claim_id)
        if claim is None:
            raise ValueError("Unknown claim")
        policy = self.policy(claim["policy_id"])
        return assess(claim, policy, self.documents(claim_id))

    def analysis(self, claim_id):
        return self._one("SELECT payload FROM analyses WHERE claim_id = ?", claim_id)

    def save_analysis(self, claim_id, analysis):
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO analyses VALUES (?, ?) ON CONFLICT (claim_id) DO NOTHING",
                (claim_id, encode(analysis)),
            )
            payload = connection.execute(
                "SELECT payload FROM analyses WHERE claim_id = ?", (claim_id,)
            ).fetchone()[0]
            self._audit(connection, claim_id, "analysis_saved", {}, "analysis")
        return json.loads(payload)

    def review(self, claim_id):
        return self._one("SELECT payload FROM reviews WHERE claim_id = ?", claim_id)

    def settlement(self, claim_id):
        """Read the local simulation snapshot associated with an approved review."""
        return self._one(
            """SELECT json_object('claim_id', claim_id, 'amount_cents', amount_cents,
                                  'timestamp', timestamp)
               FROM settlements WHERE claim_id = ?""",
            claim_id,
        )

    def save_review(self, claim_id, decision):
        if decision.get("claim_id", claim_id) != claim_id:
            raise ValueError("Review claim identifier mismatch")
        if decision.get("decision") not in REVIEW_STATUSES:
            raise ValueError("Unknown review decision")
        if decision.get("reviewer") != "demo-adjuster":
            raise PermissionError("Review requires the demo-adjuster identity")
        if not all(isinstance(decision.get(key), str) for key in ("comments", "timestamp")):
            raise ValueError("Review comments and timestamp must be strings")
        if len(decision["comments"]) > 2000:
            raise ValueError("Review comments exceed 2000 characters")
        try:
            timestamp = datetime.fromisoformat(decision["timestamp"])
        except ValueError as exc:
            raise ValueError("Review requires an ISO 8601 timestamp") from exc
        if timestamp.tzinfo is None:
            raise ValueError("Review timestamp must include a timezone")
        if "recommendation_version" not in decision:
            raise ValueError("Recommendation version is required")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            prior = connection.execute(
                "SELECT payload FROM reviews WHERE claim_id = ?", (claim_id,)
            ).fetchone()
            if prior:
                stored = json.loads(prior[0])
                if stored != decision:
                    raise ValueError("A different terminal review is already recorded")
                return stored
            analysis = connection.execute(
                "SELECT payload FROM analyses WHERE claim_id = ?", (claim_id,)
            ).fetchone()
            if not analysis:
                raise ValueError("Review requires a stored recommendation")
            version = json.loads(analysis[0]).get("recommendation_version", "1")
            if decision["recommendation_version"] != version:
                raise ValueError("Review recommendation version mismatch")
            connection.execute("INSERT INTO reviews VALUES (?, ?)", (claim_id, encode(decision)))
            if decision["decision"] == "approve":
                provisional = self.rules(claim_id)["provisional_cents"]
                if provisional is not None:
                    connection.execute(
                        "INSERT INTO settlements VALUES (?, ?, ?)",
                        (claim_id, provisional, decision["timestamp"]),
                    )
            self._audit(connection, claim_id, "review_saved", decision, "review")
        return decision

    @staticmethod
    def _audit(connection, claim_id, event, details, operation_id):
        connection.execute("""
            INSERT INTO audit (claim_id, operation_id, timestamp, event, details)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (claim_id, operation_id) DO NOTHING
        """, (claim_id, operation_id, now(), event, encode(details)))

    def audit(self, claim_id, event, details, operation_id=None):
        with self.connect() as connection:
            self._audit(connection, claim_id, event, details, operation_id or uuid4().hex)

    def history(self, claim_id):
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT timestamp, event, details FROM audit WHERE claim_id = ? ORDER BY sequence",
                (claim_id,),
            )
            return [
                {"timestamp": timestamp, "event": event, "details": json.loads(details)}
                for timestamp, event, details in rows
            ]


def assess(claim, policy, documents):
    """Apply fictional terms to source records. All amounts are integer cents."""
    flags, missing, conflicts = [], [], []
    kinds = {document["kind"] for document in documents}
    amounts = {
        document["amount_cents"] for document in documents
        if document["kind"] == "estimate" and "amount_cents" in document
    }
    descriptions = {
        document["incident_type"] for document in documents if "incident_type" in document
    }
    if claim.get("duplicate_of"):
        flags.append("duplicate_submission")
    if len(amounts) > 1 or amounts and claim["estimate_cents"] not in amounts:
        conflicts.append("repair_estimates")
    if descriptions - {claim["loss_type"]}:
        conflicts.append("incident_descriptions")
    if claim.get("ambiguous"):
        flags.append("ambiguous_evidence")
    if policy is None:
        missing.append("policy_identifier")
    else:
        terms = policy["required_documents"].get(claim["loss_type"], [])
        missing.extend(kind for kind in terms if kind not in kinds)
        loss_date = date.fromisoformat(claim["loss_date"])
        if not date.fromisoformat(policy["effective"]) <= loss_date < date.fromisoformat(policy["expiration"]):
            flags.append("policy_out_of_term")
        if claim["vehicle_id"] != policy["vehicle"]["id"]:
            flags.append("vehicle_mismatch")
        if claim["loss_type"] in policy["exclusions"]:
            flags.append("excluded_loss")
        elif claim["loss_type"] not in policy["loss_types"]:
            flags.append("coverage_mismatch")
    provisional = None
    if flags or conflicts:
        action = "escalate"
    elif missing:
        action = "request_information"
    elif claim["estimate_cents"] is None or not amounts:
        missing.append("estimate")
        action = "request_information"
    else:
        estimate = claim["estimate_cents"]
        limit, deductible = policy["limit_cents"], policy["deductible_cents"]
        provisional = max(0, min(estimate, limit) - deductible)
        if estimate > limit:
            flags.append("coverage_limit_applied")
        if estimate < deductible:
            flags.append("below_deductible")
        action = "ready_for_review"
    return {
        "flags": flags,
        "missing": missing,
        "conflicts": conflicts,
        "provisional_cents": provisional,
        "action": action,
    }
