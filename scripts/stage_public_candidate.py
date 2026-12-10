"""Stage a review-only source snapshot, without original Git history or runtime state."""
from __future__ import annotations

import argparse
import hashlib
import posixpath
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

ALLOWLIST = (
    ".env.example",
    ".gitattributes",
    ".github/workflows/offline.yml",
    ".github/workflows/release-security.yml",
    ".gitignore",
    "LICENSE",
    "Makefile",
    "README.md",
    "SECURITY.md",
    "app.py",
    "claimiq/__init__.py",
    "claimiq/ai.py",
    "claimiq/domain.py",
    "claimiq/durable.py",
    "claimiq/embeddings.py",
    "claimiq/mcp_server.py",
    "claimiq/retrieval.py",
    "claimiq/seed.py",
    "claimiq/tools.py",
    "claimiq/worker.py",
    "constraints.txt",
    "docs/build-log.md",
    "docs/demo.md",
    "docs/portfolio-banner.svg",
    "docs/technical.md",
    "docs/temporal-recovery.md",
    "evaluations/cases.jsonl",
    "evaluations/run.py",
    "index.qmd",
    "pyproject.toml",
    "scripts/build_pdf.py",
    "scripts/manage.py",
    "tests/test_ai.py",
    "tests/test_demo.py",
    "tests/test_domain.py",
    "tests/test_temporal.py",
)


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def sanitize(path: str, data: bytes) -> bytes:
    if path not in {"README.md", "index.qmd", "docs/build-log.md"}:
        return data
    text = data.decode("utf-8")
    if path == "README.md":
        text = text.replace(" · [Technical PDF](docs/claimiq-technical.pdf)", "")
        text = "\n".join(
            line for line in text.split("\n")
            if not line.startswith(("| [Technical PDF]", "| [Interview and code-reading guide]"))
        )
    elif path == "index.qmd":
        text = "\n".join(
            line for line in text.split("\n")
            if not line.startswith(("- [Interview preparation]", "- [Technical PDF]"))
        )
    else:
        text = "\n".join(
            line for line in text.split("\n")
            if "engineering lab's Quarto project" not in line
        )
    return text.encode("utf-8")


def validate_document_links(items: list[tuple[str, bytes, bool]]) -> None:
    staged_paths = {path for path, _, _ in items}
    for path, data, _ in items:
        if not path.endswith((".md", ".qmd")):
            continue
        prose = re.sub(r"(?ms)^```[^\n]*\n.*?^```[^\n]*", "", data.decode("utf-8"))
        for link in re.findall(r"\]\(([^)\s]+)\)", prose):
            target = urlsplit(link)
            if target.scheme in {"https", "http", "mailto"} or target.netloc or not target.path:
                continue
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(target.path)))
            if target.scheme or relative not in staged_paths:
                raise SystemExit(f"Link target is outside the staged file list: {path} -> {link}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    commit = git("rev-parse", "HEAD").decode().strip()
    # Validate every allowlisted entry before creating the output directory.
    items = []
    for path in ALLOWLIST:
        entry = git("ls-tree", commit, "--", path).decode().strip()
        if not entry.startswith(("100644 blob ", "100755 blob ")):
            raise SystemExit(f"Missing or non-regular tracked file: {path}")
        data = sanitize(path, git("show", f"{commit}:{path}"))
        data.decode("utf-8")  # Binary assets are not approved by this list.
        items.append((path, data, entry.startswith("100755 ")))
    validate_document_links(items)
    output = args.output.resolve()
    root = Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
    if output == root or root in output.parents:
        raise SystemExit("Output must be outside the source checkout")
    output.mkdir(parents=True, exist_ok=False)
    for path, data, executable in items:
        target = output / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if executable:
            target.chmod(0o755)
        print(hashlib.sha256(data).hexdigest(), path)
    print(f"Staged {len(items)} allowlisted files from {commit}; no Git history copied.")


if __name__ == "__main__":
    main()
