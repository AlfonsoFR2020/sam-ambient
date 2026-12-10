import json
import subprocess
import sys

import pytest

from scripts import check_public_tree


def entry(path: bytes, mode: bytes = b"100644") -> bytes:
    return mode + b" blob " + b"a" * 40 + b"\t" + path + b"\0"


def test_path_policy_checks_normalized_names_and_entry_modes():
    assert check_public_tree.inspect_entries(
        entry(b"docs/evidence/example.json")
        + entry(b".TMP/s30/checkpoints.json")
        + entry(b"snapshot/History.SQLITE3-WAL")
        + entry(b"config/local.toml")
        + entry(b"config/sam.example.toml")
        + entry(b"src/sam_ambient/static/assets/index-test.js")
        + entry(b"data/file", b"120000")
        + entry(b"vendor", b"160000")
        + entry(b"commercial/draft.md")
        + entry(b"docs/evaluation.md")
        + entry(b".env.production")
        + entry(b".env.example")
        + entry(b"models/demo.GGUF")
        + entry(b"docs/HANDOFF_S32.md")
    ) == {
        "commercial_path_review": 1,
        "credential_path_review": 1,
        "database_or_journal": 1,
        "evidence_or_recovery_review": 1,
        "internal_record_review": 1,
        "local_configuration_review": 1,
        "local_state_or_recovery": 1,
        "model_or_binary_review": 1,
        "symlink_or_submodule_review": 2,
    }


@pytest.mark.parametrize(
    ("tree_type", "status", "code"),
    [
        (b"tree\n", "review_required", 1),
        (b"commit\n", "unavailable", 2),
    ],
)
def test_report_is_redacted_and_git_reads_only_local_objects(
    monkeypatch, capsys, tree_type, status, code
):
    tree = "a" * 40
    monkeypatch.setattr(sys, "argv", ["check_public_tree", "--tree", tree])

    def read(args, *, stderr, env):
        assert args[:2] == ["git", "--no-replace-objects"]
        assert args[-1] == tree
        assert stderr == subprocess.DEVNULL
        assert env["GIT_NO_LAZY_FETCH"] == "1"
        return tree_type if args[2] == "cat-file" else entry(b"private\nlabel.db")

    monkeypatch.setattr(subprocess, "check_output", read)
    assert check_public_tree.main() == code
    output = capsys.readouterr().out
    assert "label.db" not in output
    report = json.loads(output)
    assert report["status"] == status
    assert "file contents and credentials" in report["not_checked"]


def test_empty_tree_is_clear_but_truncated_listing_is_invalid():
    assert check_public_tree.inspect_entries(b"") == {}
    with pytest.raises(ValueError, match="Incomplete"):
        check_public_tree.inspect_entries(entry(b"file")[:-1])
