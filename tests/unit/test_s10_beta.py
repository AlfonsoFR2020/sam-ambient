"""Read-only beta plan must reject Windows aliases and live profile overlap."""

import pytest

from scripts import beta_preflight


@pytest.mark.parametrize("name", ["NUL", "CON", "com1", "LPT9", "beta.", "beta "])
def test_windows_aliases_cannot_be_profiles(tmp_path, name):
    assert not beta_preflight.proposed_profile(tmp_path, tmp_path / ".sam/beta-profiles" / name)


@pytest.mark.parametrize("relation", ["same", "ancestor", "child"])
def test_live_appdata_overlap_is_rejected(tmp_path, monkeypatch, relation):
    candidate = tmp_path / ".sam/beta-profiles/new"
    live = {"same": candidate, "ancestor": candidate.parent, "child": candidate / "local"}[relation]
    monkeypatch.setenv("LOCALAPPDATA", str(live))
    assert not beta_preflight.proposed_profile(tmp_path, candidate)
    assert not candidate.exists()


def test_live_workspace_storage_prevents_nested_beta(tmp_path):
    state = tmp_path / ".sam/state.db"
    state.parent.mkdir()
    state.write_bytes(b"synthetic marker, never opened as database")
    assert not beta_preflight.proposed_profile(tmp_path, tmp_path / ".sam/beta-profiles/new")


def test_linked_ancestor_is_rejected_without_following_it(tmp_path, monkeypatch):
    from pathlib import Path

    linked = tmp_path / ".sam/beta-profiles"
    monkeypatch.setattr(Path, "is_junction", lambda p: p == linked)
    assert not beta_preflight.proposed_profile(tmp_path, linked / "new")


@pytest.mark.parametrize("alias", [False, True])
def test_clean_plan_is_readonly_and_never_discloses_override_values(tmp_path, monkeypatch, alias):
    import os

    from tests.unit.test_r1_release_gate import ROOT

    for name in list(os.environ):
        if name.startswith("SAM_"):
            monkeypatch.delenv(name)
    candidate = tmp_path / ".sam/beta-profiles/fresh"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "separate-live"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "other-live"))
    if alias:
        candidate = type(candidate)(str(candidate).swapcase())
    config = tmp_path / "config/sam.example.toml"
    config.parent.mkdir()
    config.write_bytes((ROOT / "config/sam.example.toml").read_bytes())
    monkeypatch.setattr(
        beta_preflight, "inspect_assets", lambda root: {"sourceDirtyAtBuild": False}
    )
    monkeypatch.setattr(beta_preflight, "inspect_versions", lambda root: {"pyproject": "0.2.5"})
    monkeypatch.setattr(beta_preflight.subprocess, "check_output", lambda *a, **kw: "")
    if alias and os.name != "nt":
        # A changed-case path is a different location on case-sensitive hosts.
        assert not beta_preflight.proposed_profile(tmp_path, candidate)
        return
    assert beta_preflight.proposed_profile(tmp_path, candidate)
    report = beta_preflight.collect(tmp_path, candidate)
    assert report["facts"]["beta_plan"]["required_flags"] == ["--no-voice", "--no-tts"]
    assert not candidate.exists()
    monkeypatch.setenv("SAM_ROOT", "synthetic-secret-path-do-not-echo")
    report = beta_preflight.collect(tmp_path, candidate)
    assert next(c for c in report["checks"] if c["id"] == "inherited-overrides")["status"] == "FAIL"
    assert "synthetic-secret-path-do-not-echo" not in str(report)


def test_linked_parent_is_rejected_before_child_probe(tmp_path, monkeypatch):
    from pathlib import Path

    linked = tmp_path / ".sam/beta-profiles"
    child = linked / "new"
    original = Path.is_symlink

    def probe(path):
        if path == child:
            raise AssertionError("Must not inspect a child through a linked ancestor")
        return original(path)

    monkeypatch.setattr(Path, "is_symlink", probe)
    monkeypatch.setattr(Path, "is_junction", lambda path: path == linked)
    assert not beta_preflight.proposed_profile(tmp_path, child)


def test_unc_environment_is_rejected_without_resolving_share(tmp_path, monkeypatch):
    from pathlib import Path

    original = Path.resolve

    def resolve(path, *args, **kwargs):
        if path.as_posix().startswith("//"):
            raise AssertionError("No remote filesystem resolution in offline preflight")
        return original(path, *args, **kwargs)

    monkeypatch.setenv("APPDATA", "//synthetic.invalid/private")
    monkeypatch.setattr(Path, "resolve", resolve)
    assert not beta_preflight.proposed_profile(tmp_path, tmp_path / ".sam/beta-profiles/new")


def test_unreadable_ancestor_fails_without_exposing_exception(tmp_path, monkeypatch):
    from pathlib import Path

    def denied(path):
        raise PermissionError("synthetic-sensitive-path-must-not-be-reported")

    monkeypatch.setattr(Path, "is_junction", denied)
    assert not beta_preflight.proposed_profile(tmp_path, tmp_path / ".sam/beta-profiles/new")
