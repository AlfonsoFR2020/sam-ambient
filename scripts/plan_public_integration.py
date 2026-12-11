"""Inventory the local delta between two exact trees for private review."""

import argparse
import json
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

from scripts.check_public_tree import (
    NOT_CHECKED,
    git_read,
    path_findings,
    read_entries,
    tree_entries,
)

Entry = tuple[str, str]
EXCLUSION_HINTS = {
    "commercial_path_review",
    "credential_path_review",
    "database_or_journal",
    "internal_record_review",
    "evidence_or_recovery_review",
    "local_state_or_recovery",
    "local_configuration_review",
}


def classify(path: str, issues: set[str]) -> str:
    name = path.casefold()
    if "evidence_or_recovery_review" in issues:
        return "private_evidence"
    if issues & {"internal_record_review", "commercial_path_review"}:
        return "internal_records"
    if name.startswith("src/sam_ambient/static/"):
        return "generated_assets"
    if name.startswith(("tests/", "ui/tests/")):
        return "tests"
    if name.startswith((".github/", "packaging/", "ui/src-tauri/")) or name in {
        "pyproject.toml",
        "uv.lock",
        "ui/package.json",
        "ui/pnpm-lock.yaml",
    }:
        return "packaging"
    if name.startswith(("src/", "ui/src/")):
        return "production_source"
    if name.startswith("docs/") or name in {"readme.md", "changelog.md", "contributing.md"}:
        return "public_documentation_review"
    return "other_review"


def make_plan(
    baseline: str,
    candidate: str,
    before: dict[str, Entry],
    after: dict[str, Entry],
    binary_paths: set[str],
) -> dict:
    paths = before.keys() | after.keys()
    folded = Counter(path.casefold() for path in paths)
    changes = []
    for path in sorted(paths):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        old_mode = old[0] if old else ""
        new_mode = new[0] if new else ""
        issues = set(path_findings(path, old_mode)) | set(path_findings(path, new_mode))
        category = classify(path, issues)
        if path in binary_paths:
            issues.add("git_binary_review")
        if category == "generated_assets":
            issues.add("canonical_rebuild_review")
        if folded[path.casefold()] > 1 or "\\" in path or not path.isprintable():
            issues.add("ambiguous_path")
        if old is None:
            change = "added"
        elif new is None:
            change = "deleted"
        elif old_mode[:3] != new_mode[:3]:
            change = "type_changed"
        else:
            change = "modified"
        changes.append(
            {
                "path": path,
                "change": change,
                "category": category,
                "before": old,
                "after": new,
                "issues": sorted(issues),
                "decision": "unresolved",
            }
        )
    return {"schema": 1, "baseline": baseline, "candidate": candidate, "changes": changes}


def restore_decisions(plan: dict, review: dict) -> dict:
    # Compare the immutable fields after normalizing entry tuples to JSON arrays.
    fresh = json.loads(json.dumps(plan))
    if not isinstance(review, dict) or not isinstance(review.get("changes"), list):
        raise ValueError("Invalid review manifest")
    if len(fresh["changes"]) != len(review["changes"]):
        raise ValueError("Review inventory changed")
    for row, reviewed in zip(fresh["changes"], review["changes"], strict=True):
        if not isinstance(reviewed, dict):
            raise ValueError("Invalid review entry")
        decision = reviewed.get("decision")
        if decision not in ("unresolved", "reviewed", "excluded"):
            raise ValueError("Invalid review decision")
        if decision == "reviewed" and "ambiguous_path" in row["issues"]:
            raise ValueError("Ambiguous path requires exclusion or a new candidate")
        row["decision"] = decision
    if fresh != review:
        raise ValueError("Review inputs changed")
    return fresh


def review_queue(plan: dict) -> tuple[dict, dict]:
    """Group verified rows without changing their individual review decisions."""
    groups = defaultdict(list)
    object_paths = defaultdict(set)
    risks: Counter[str] = Counter()
    categories: Counter[str] = Counter()
    exclusions = 0
    for row in sorted(plan["changes"], key=lambda item: item["path"]):
        path = row["path"]
        *folders, filename = path.split("/")
        depth = 4 if folders[:2] == ["src", "sam_ambient"] else 3
        directory = "/".join(folders[:depth]) or "."
        issues = set(row["issues"])
        if filename.casefold().startswith(
            ("license", "licence", "copying", "notice", "third_party")
        ):
            issues.add("licensing_record_review")
        candidate = row["decision"] == "unresolved" and bool(issues & EXCLUSION_HINTS)
        exclusions += candidate
        risks.update(issues)
        categories[row["category"]] += 1
        key = (row["category"], directory, row["change"], tuple(sorted(issues)))
        groups[key].append(
            {"path": path, "decision": row["decision"], "exclusion_candidate": candidate}
        )
        for entry in (row["before"], row["after"]):
            if entry and entry[0] in {"100644", "100755"}:
                object_paths[entry[1]].add(path)

    shared = [
        {"object": oid, "paths": sorted(paths)}
        for oid, paths in sorted(object_paths.items())
        if len(paths) > 1
    ]
    batch_categories = Counter(key[0] for key in groups)
    summary = {
        "baseline": plan["baseline"],
        "candidate": plan["candidate"],
        "paths": len(plan["changes"]),
        "batches": len(groups),
        "batches_by_category": dict(sorted(batch_categories.items())),
        "paths_by_category": dict(sorted(categories.items())),
        "changes": dict(sorted(Counter(row["change"] for row in plan["changes"]).items())),
        "decisions": dict(sorted(Counter(row["decision"] for row in plan["changes"]).items())),
        "risks": dict(sorted(risks.items())),
        "exclusion_candidates": exclusions,
        "repeated_blobs": len(shared),
    }
    batches = [
        {
            "category": category,
            "directory": directory,
            "change": change,
            "risks": issues,
            "rows": rows,
        }
        for (category, directory, change, issues), rows in sorted(groups.items())
    ]
    return summary, {"schema": 1, "summary": summary, "batches": batches, "repeated_blobs": shared}


def binary_paths(baseline: str, candidate: str) -> set[str]:
    raw = git_read(
        "diff-tree",
        "-r",
        "--numstat",
        "-z",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--ignore-submodules=none",
        baseline,
        candidate,
        "--",
    )
    if raw and not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git diff")
    result = set()
    for entry in raw.split(b"\0")[:-1]:
        added, deleted, path = entry.split(b"\t", 2)
        if added == deleted == b"-":
            result.add(path.decode("utf-8", "surrogateescape"))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Pending gates: " + "; ".join(NOT_CHECKED)
    )
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--review", type=Path)
    parser.add_argument("--format", choices=("summary", "manifest", "queue"), default="summary")
    args = parser.parse_args()
    try:
        before = read_entries(tree_entries(args.baseline))
        after = read_entries(tree_entries(args.candidate))
        plan = make_plan(
            args.baseline.lower(),
            args.candidate.lower(),
            before,
            after,
            binary_paths(args.baseline, args.candidate),
        )
        if args.review is not None:
            plan = restore_decisions(plan, json.loads(args.review.read_text(encoding="utf-8")))
    except (OSError, subprocess.CalledProcessError, ValueError):
        parser.exit(2, "Tree inputs or review manifest could not be verified.\n")
    if args.format == "manifest":
        output = plan
    else:
        summary, queue = review_queue(plan)
        output = queue if args.format == "queue" else summary
    print(json.dumps(output, separators=(",", ":")))
    return int(any(row["decision"] == "unresolved" for row in plan["changes"]))


if __name__ == "__main__":
    raise SystemExit(main())
