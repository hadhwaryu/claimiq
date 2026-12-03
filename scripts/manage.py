"""Manage only the local ClaimIQ demo processes and generated state."""

import asyncio
import fcntl
import importlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parents[1]
RUN = BASE / ".run"
STATE = RUN / "processes.json"
load_dotenv(BASE / ".env")
DATA = Path(os.getenv("CLAIMIQ_DATA", str(BASE / "data"))).resolve()
ADDRESS = "127.0.0.1:7233"
os.environ.setdefault("CLAIMIQ_DATA", str(DATA))
MODE = os.getenv("CLAIMIQ_MODE", "offline")
PORTS = (7233, 8233, 8501)


def fingerprint(pid):
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "stat=", "-o", "lstart="],
        capture_output=True, text=True, check=False,
    )
    state, _, started = result.stdout.strip().partition(" ")
    return started.strip() if state and not state.startswith("Z") else ""


def owned(entry):
    return bool(entry["fingerprint"] and fingerprint(entry["pid"]) == entry["fingerprint"])


def entries():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def stop():
    running = entries()
    for entry in reversed(list(running.values())):
        if owned(entry):
            try:
                os.kill(entry["pid"], signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 12
    while any(map(owned, running.values())) and time.monotonic() < deadline:
        time.sleep(0.2)
    remaining = [name for name, entry in running.items() if owned(entry)]
    if remaining:
        raise RuntimeError("Still running: " + ", ".join(remaining))
    STATE.unlink(missing_ok=True)


def temporal_client():
    from temporalio.client import Client
    return Client.connect(os.getenv("CLAIMIQ_TEMPORAL", ADDRESS))


async def worker_available():
    from temporalio.api.enums.v1 import TaskQueueType
    from temporalio.api.taskqueue.v1 import TaskQueue
    from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
    from claimiq.durable import TASK_QUEUE

    client = await temporal_client()
    for queue_type in (TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW, TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY):
        result = await client.workflow_service.describe_task_queue(
            DescribeTaskQueueRequest(namespace=client.namespace, task_queue=TaskQueue(name=TASK_QUEUE),
                                     task_queue_type=queue_type),
        )
        if not result.pollers:
            return False
    return True


def wait_until(predicate, description, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, RuntimeError, TimeoutError):
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{description} did not become ready. Inspect .run/*.log.")


def streamlit_ready():
    with urlopen("http://127.0.0.1:8501/_stcore/health", timeout=1) as response:
        return response.read() == b"ok"


def start():
    if MODE not in {"offline", "live"}:
        raise RuntimeError("Set CLAIMIQ_MODE to offline or live.")
    if os.getenv("CLAIMIQ_TEMPORAL", ADDRESS) != ADDRESS:
        raise RuntimeError("make start manages 127.0.0.1:7233. Use the worker directly for another address.")
    if all(owned(entry) for entry in entries().values()) and len(entries()) == 3:
        print("ClaimIQ is already running at http://127.0.0.1:8501")
        return
    if any(map(owned, entries().values())):
        raise RuntimeError("A partial ClaimIQ stack is running. Run make stop before restarting the stack.")
    busy = [port for port in PORTS if occupied(port)]
    if busy:
        raise RuntimeError(f"Ports already in use: {busy}. Stop the conflicting service first.")
    if not shutil.which("temporal"):
        raise RuntimeError("Install the Temporal CLI and put it on PATH.")
    if MODE == "live":
        check_live()
    commands = {
        "temporal": ["temporal", "server", "start-dev", "--ip", "127.0.0.1",
                     "--port", "7233", "--ui-port", "8233", "--db-filename", str(DATA / "temporal.sqlite")],
        "worker": [sys.executable, "-m", "claimiq.worker"],
        "streamlit": [sys.executable, "-m", "streamlit", "run", "app.py",
                      "--server.address", "127.0.0.1", "--server.port", "8501",
                      "--server.headless", "true", "--browser.gatherUsageStats", "false"],
    }
    seed()
    acquired = {}
    try:
        for name, command in commands.items():
            with (RUN / f"{name}.log").open("ab") as log:
                child = subprocess.Popen(command, cwd=BASE, stdin=subprocess.DEVNULL, stdout=log,
                                         stderr=subprocess.STDOUT, start_new_session=True)
            identity = fingerprint(child.pid)
            if not identity:
                raise RuntimeError(f"{name} exited during launch or its process identity is unavailable.")
            acquired[name] = {"pid": child.pid, "fingerprint": identity}
            STATE.write_text(json.dumps(acquired))
            if name == "temporal":
                wait_until(lambda: occupied(7233), "Temporal service")
            elif name == "worker":
                wait_until(lambda: asyncio.run(asyncio.wait_for(worker_available(), timeout=2)), "Worker")
        wait_until(streamlit_ready, "Streamlit")
    except BaseException:
        stop()
        raise
    print(f"ClaimIQ ({MODE})  http://127.0.0.1:8501")
    print("Temporal UI       http://127.0.0.1:8233")


def check_live():
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Set OPENAI_API_KEY in the environment or local .env for live operation.")
    from claimiq.domain import Store
    from claimiq.retrieval import client, model_name, verify

    async def verify_live():
        async with client() as api:
            await api.models.retrieve(model_name())
            return await verify(Store(DATA), api)

    print(f"OpenAI {model_name()} · verified index", asyncio.run(verify_live()))


def seed():
    subprocess.run([sys.executable, "-m", "claimiq.seed"], cwd=BASE, check=True)


def doctor():
    from claimiq.domain import Store

    failures = []
    for module in ("openai", "temporalio", "streamlit", "mcp", "reportlab", "pydantic", "PIL"):
        importlib.import_module(module)
    print(f"Python {sys.version.split()[0]} · mode {MODE}")
    temporal = shutil.which("temporal")
    print("Temporal CLI", temporal or "missing")
    if not temporal:
        failures.append("Install the Temporal CLI and put it on PATH.")
    if MODE not in {"offline", "live"}:
        failures.append("Set CLAIMIQ_MODE to offline or live.")
    for port in PORTS:
        print(f"Port {port}", "listening" if occupied(port) else "free")
    store = Store(DATA)
    try:
        claims = store.list_claims() if store.database.is_file() else []
    except sqlite3.DatabaseError:
        claims = []
        failures.append("Cannot read the demo SQLite database. Stop the app and run make reset for the default demo.")
    else:
        if not claims:
            failures.append("No claims. Run make seed to initialize the demo database.")
    if claims:
        docs = store.guidelines()
        docs.extend(doc for claim in claims for doc in store.documents(claim["id"]))
        for policy in sorted({claim["policy_id"] for claim in claims if claim["policy_id"] and store.policy(claim["policy_id"])}):
            docs.extend(store.policy_documents(policy))
        absent = []
        for doc in docs:
            try:
                store.document_path(doc)
            except ValueError:
                absent.append(doc["id"])
        print(f"SQLite contains {len(claims)} claims and {len(docs)} associated document records.")
        if absent:
            failures.append(f"{len(absent)} documents unavailable. Run make seed to restore synthetic evidence.")
        from claimiq.tools import invoke_mcp, mcp_session

        async def check_mcp():
            claim_id = claims[0]["id"]
            async with mcp_session(store, claim_id) as session:
                result = await invoke_mcp(session, "get_claim", {"claim_id": claim_id})
                if result.get("error"):
                    raise RuntimeError("MCP claim lookup failed.")

        asyncio.run(check_mcp())
        print("MCP discovery and scoped claim lookup succeeded.")
    if occupied(7233):
        try:
            if not asyncio.run(asyncio.wait_for(worker_available(), timeout=4)):
                failures.append("Temporal is listening but the ClaimIQ worker is not polling.")
        except (RuntimeError, TimeoutError):
            failures.append("Could not inspect Temporal. Inspect .run/temporal.log.")
    else:
        print("Temporal and worker checks are pending startup.")
    if MODE == "live":
        check_live()
    if failures:
        raise RuntimeError("\n".join(failures))


def reset():
    if DATA != BASE / "data":
        raise RuntimeError("Reset applies only to this project's default data directory.")
    if any(map(owned, entries().values())) or any(map(occupied, PORTS)):
        raise RuntimeError("Stop the local demo before reset.")
    if DATA.exists():
        archive = RUN / datetime.now(timezone.utc).strftime("data-%Y%m%dT%H%M%S%fZ")
        DATA.rename(archive)
        print(f"Previous demo state moved to {archive}")
        if (archive / "retrieval.json").exists():
            DATA.mkdir()
            shutil.copy2(archive / "retrieval.json", DATA / "retrieval.json")
    seed()


def main():
    os.chdir(BASE)
    RUN.mkdir(exist_ok=True)
    commands = {"seed": seed, "start": start, "stop": stop, "doctor": doctor, "reset": reset}
    try:
        with (RUN / "manage.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            commands[sys.argv[1]]()
    except (RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
