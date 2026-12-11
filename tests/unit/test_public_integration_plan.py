import json

import pytest

from scripts import plan_public_integration
from scripts.plan_public_integration import make_plan, restore_decisions


def test_change_manifest_keeps_risks_and_requires_explicit_decisions():
    base = {
        "docs/old.md": ("100644", "1"),
        "src/link.py": ("100644", "2"),
        "src/main.py": ("100644", "1"),
    }
    candidate = {
        "docs/evidence/private.png": ("100644", "3"),
        "src/link.py": ("120000", "4"),
        "src/main.py": ("100644", "5"),
        "src/sam_ambient/static/index.html": ("100644", "6"),
    }
    plan = make_plan("base", "candidate", base, candidate, {"docs/evidence/private.png"})
    rows = {row["path"]: row for row in plan["changes"]}
    assert rows["src/main.py"]["change"] == "modified"
    assert rows["src/main.py"]["category"] == "production_source"
    assert rows["docs/old.md"]["change"] == "deleted"
    assert rows["src/link.py"]["change"] == "type_changed"
    assert "symlink_or_submodule_review" in rows["src/link.py"]["issues"]
    assert rows["docs/evidence/private.png"]["change"] == "added"
    assert rows["docs/evidence/private.png"]["category"] == "private_evidence"
    assert "git_binary_review" in rows["docs/evidence/private.png"]["issues"]
    assert rows["src/sam_ambient/static/index.html"]["category"] == "generated_assets"
    assert all(row["decision"] == "unresolved" for row in rows.values())


def test_changed_inventory_and_unsafe_review_fail_closed():
    plan = make_plan(
        "base", "candidate", {}, {"src/X.py": ("100644", "1"), "src/x.py": ("100644", "2")}, set()
    )
    review = json.loads(json.dumps(plan))
    review["changes"][0]["decision"] = "excluded"
    assert restore_decisions(plan, review) == review
    review["changes"][0]["decision"] = "reviewed"
    with pytest.raises(ValueError):
        restore_decisions(plan, review)
    review["changes"][0]["decision"] = "excluded"
    review["candidate"] = "other"
    with pytest.raises(ValueError):
        restore_decisions(plan, review)


def test_binary_detection_uses_local_numstat_without_external_helpers(monkeypatch):
    def read(*args):
        assert args[-3:] == ("base", "candidate", "--")
        assert "--no-ext-diff" in args
        assert "--no-textconv" in args
        return b"-\t-\tassets/a\tb.bin\0" + b"1\t7\tsrc/example.py\0"

    monkeypatch.setattr(plan_public_integration, "git_read", read)
    assert plan_public_integration.binary_paths("base", "candidate") == {"assets/a\tb.bin"}
