import json

from scripts.plan_public_integration import make_plan, review_queue


def test_queue_preserves_path_decisions_and_summary_stays_aggregate():
    baseline = {"docs/LICENSE-local": ("100644", "same"), "src/old.py": ("100644", "old")}
    candidate = {
        "docs/evidence/private-label.png": ("100644", "same"),
        "docs/LICENSE-local": ("100644", "new"),
        "src/sam_ambient/core/providers/new.py": ("100644", "same"),
    }
    plan = make_plan("base", "candidate", baseline, candidate, {"docs/evidence/private-label.png"})
    plan["changes"][0]["decision"] = "reviewed"
    summary, private = review_queue(plan)
    assert summary["baseline"] == "base"
    assert summary["candidate"] == "candidate"
    assert summary["paths"] == 4
    assert summary["decisions"] == {"reviewed": 1, "unresolved": 3}
    assert summary["risks"]["licensing_record_review"] == 1
    assert summary["exclusion_candidates"] == 1
    assert summary["repeated_blobs"] == 1
    assert "private-label" not in json.dumps(summary)
    assert "same" not in json.dumps(summary)
    assert len(private["repeated_blobs"][0]["paths"]) == 3
    assert review_queue(plan) == (summary, private)
    assert plan["changes"][0]["decision"] == "reviewed"
    assert "review_hints" not in plan["changes"][0]
