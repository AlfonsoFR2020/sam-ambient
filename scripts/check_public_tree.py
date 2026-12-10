"""Offline filename and entry-mode preflight for an exact proposed Git tree."""

import argparse
import json
import os
import re
import subprocess
from collections import Counter

DATABASE = re.compile(r"\.(db|sqlite3?)(-(wal|shm|journal))?$")
COMMERCIAL = re.compile(r"(?:^|[._-])(?:commercial|human[-_]edge|valuation)(?:$|[._-])")
MODEL_EXTENSIONS = (".gguf", ".safetensors", ".onnx", ".pt", ".pth", ".tflite")
PRIVATE_DIRS = {".tmp", ".sam", ".codex", ".aws", ".ssh", ".venv", "node_modules"}
NOT_CHECKED = [
    "file contents and credentials",
    "reachable Git history, refs, and Git LFS objects",
    "ownership, licenses, and confidentiality",
    "canonical frontend provenance and built release payloads",
]


def path_findings(path: str, mode: str):
    parts = path.casefold().split("/")
    name = parts[-1]

    if mode in ("120000", "160000"):
        yield "symlink_or_submodule_review"
    if PRIVATE_DIRS.intersection(parts):
        yield "local_state_or_recovery"
    if DATABASE.search(name):
        yield "database_or_journal"
    if (
        name in {".env", ".netrc", "_netrc", ".npmrc", ".pypirc", "credentials.json"}
        or (name.startswith(".env.") and name != ".env.example")
        or name.endswith((".pem", ".key", ".pfx", ".p12", ".kdbx"))
    ):
        yield "credential_path_review"
    if parts[0] == "config" and name.endswith(".toml") and name != "sam.example.toml":
        yield "local_configuration_review"
    if name.endswith((*MODEL_EXTENSIONS, ".exe", ".dll", ".msi", ".so", ".dylib")):
        yield "model_or_binary_review"
    if parts[:2] == ["docs", "evidence"] or name.endswith((".patch", ".bundle", ".dump")):
        yield "evidence_or_recovery_review"
    if name == "readme_handoff.md" or (
        parts[0] == "docs" and name.startswith(("handoff_", "beta_owner_"))
    ):
        yield "internal_record_review"
    if any(COMMERCIAL.search(part) for part in parts):
        yield "commercial_path_review"


def read_entries(raw: bytes) -> dict[str, tuple[str, str]]:
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git tree listing")
    entries = {}
    for entry in raw.split(b"\0")[:-1]:
        metadata, path = entry.split(b"\t", 1)
        mode, _, oid = metadata.decode("ascii").split()
        entries[path.decode("utf-8", "surrogateescape")] = (mode, oid)
    return entries


def inspect_entries(raw: bytes) -> dict[str, int]:
    findings = Counter(
        finding
        for path, (mode, _) in read_entries(raw).items()
        for finding in path_findings(path, mode)
    )
    return dict(sorted(findings.items()))


def git_read(*args: str) -> bytes:
    return subprocess.check_output(
        ["git", "--no-replace-objects", *args],
        stderr=subprocess.DEVNULL,
        env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
    )


def tree_entries(tree: str) -> bytes:
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", tree):
        raise ValueError("Expected a full Git object ID")
    if git_read("cat-file", "-t", tree).strip() != b"tree":
        raise ValueError("Expected a tree object")
    return git_read("ls-tree", "-r", "-z", "--full-tree", tree)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="Exact Git tree object ID")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", args.tree):
        parser.error("--tree must be a full Git object ID")

    try:
        findings = inspect_entries(tree_entries(args.tree))
    except (OSError, subprocess.CalledProcessError, ValueError):
        print(json.dumps({"status": "unavailable", "not_checked": ["tree listing", *NOT_CHECKED]}))
        return 2

    print(
        json.dumps(
            {
                "tree": args.tree.lower(),
                "status": "review_required" if findings else "no_path_findings",
                "findings": findings,
                "not_checked": NOT_CHECKED,
            }
        )
    )
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
