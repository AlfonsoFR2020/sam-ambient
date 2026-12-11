"""Normative source/Python payload and non-invasive beta-preflight regressions."""

import io
import sys
import tarfile
import zipfile

import pytest

from sam_ambient import __version__
from scripts import check_release
from tests.unit.test_r1_release_gate import test_dist_checks_package_static_bytes as fixture


@pytest.mark.parametrize(
    "damage",
    [
        "none",
        "backend",
        "missing",
        "notice",
        "config",
        "private",
        "traversal",
        "duplicate",
        "foreign",
    ],
)
def test_release_gate_checks_backend_and_safe_payload(tmp_path, monkeypatch, damage):
    fixture(tmp_path, monkeypatch, "none")
    files = {
        "src/sam_ambient/runtime.py": b"# synthetic saved-answer ordering\n",
        "src/sam_ambient/core/storage/sqlite.py": b"# synthetic private read\n",
        "THIRD_PARTY.md": b"synthetic notices\n",
        "config/sam.example.toml": b"schema_version = 1\n",
        "LICENSE": b"synthetic license\n",
        "NOTICE": b"synthetic notice\n",
    }
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    wheel = tmp_path / f"dist/sam_ambient-{__version__}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "a") as archive:
        for name, data in files.items():
            target = (
                name.removeprefix("src/")
                if name.startswith("src/")
                else {
                    "THIRD_PARTY.md": "sam_ambient/THIRD_PARTY.md",
                    "config/sam.example.toml": "sam_ambient/sam.example.toml",
                    "LICENSE": f"sam_ambient-{__version__}.dist-info/licenses/LICENSE",
                    "NOTICE": f"sam_ambient-{__version__}.dist-info/licenses/NOTICE",
                }[name]
            )
            if damage == "missing" and name.endswith("runtime.py"):
                continue
            if (damage == "backend" and name.endswith("runtime.py")) or (
                damage == "notice" and name == "NOTICE"
            ):
                data = b"stale synthetic payload"
            archive.writestr(target, data)
        if damage == "foreign":
            archive.writestr("private/owner.txt", b"synthetic private payload")
        if damage == "private":
            archive.writestr("sam_ambient/memory.sqlite3", b"synthetic private data")
        if damage == "traversal":
            archive.writestr("sam_ambient/../outside.py", b"unsafe path")
        if damage == "duplicate":
            with pytest.warns(UserWarning, match="Duplicate"):
                archive.writestr("sam_ambient/runtime.py", b"duplicated")
    source = tmp_path / f"dist/sam_ambient-{__version__}.tar.gz"
    with tarfile.open(source, "r:gz") as archive:
        entries = [(m.name, archive.extractfile(m).read()) for m in archive.getmembers()]
    entries += [
        (f"sam_ambient-{__version__}/" + name, data)
        for name, data in files.items()
        if not (damage == "config" and name == "config/sam.example.toml")
    ]
    with tarfile.open(source, "w:gz") as archive:
        for name, data in entries:
            item = tarfile.TarInfo(name)
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
    monkeypatch.setattr(sys, "argv", ["check_release", "--dist"])
    if damage == "none":
        assert check_release.main() == 0
    else:
        with pytest.raises(SystemExit, match="payload"):
            check_release.main()


@pytest.mark.parametrize("profile_kind", ["new", "existing", "outside", "omitted"])
def test_beta_preflight_is_read_only_and_reports_unrun_gates(tmp_path, monkeypatch, profile_kind):
    import json
    import os
    import socket
    import sqlite3

    from scripts import beta_preflight
    from tests.unit.test_r1_release_gate import ROOT

    def forbidden(*args, **kwargs):
        raise AssertionError("Preflight must not initialize devices/network/databases")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(
        beta_preflight, "inspect_assets", lambda root: {"sourceDirtyAtBuild": False}
    )
    monkeypatch.setattr(beta_preflight, "inspect_versions", lambda root: {"pyproject": __version__})
    monkeypatch.setattr(
        beta_preflight.subprocess,
        "check_output",
        lambda *a, **kw: "" if "status" in a[0] else "a" * 40,
    )
    monkeypatch.setattr(beta_preflight.importlib.metadata, "version", lambda name: "synthetic")
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "SAM_ROOT"):
        monkeypatch.setenv(key, str(tmp_path.parent / f"synthetic-live-{key}"))
    config = tmp_path / "config/sam.example.toml"
    config.parent.mkdir()
    config.write_bytes((ROOT / "config/sam.example.toml").read_bytes())
    profile = tmp_path / ".sam/beta-profiles/disposable"
    if profile_kind == "existing":
        profile.mkdir(parents=True)
        (profile / "private.txt").write_text("synthetic content must not be read")
    if profile_kind == "outside":
        profile = tmp_path.parent / "outside-profile"
    before = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    environment = dict(os.environ)
    report = beta_preflight.collect(tmp_path, None if profile_kind == "omitted" else profile)
    after = {str(p): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert before == after and environment == dict(os.environ)
    assert report["read_only"] and not report["release_authorized"]
    checks = {row["id"]: row for row in report["checks"]}
    assert (
        checks["profile-plan"]["status"]
        == {"new": "PASS", "existing": "FAIL", "outside": "FAIL", "omitted": "NOT RUN"}[
            profile_kind
        ]
    )
    assert checks["profile-launch"]["status"] == "NOT RUN"
    assert checks["hosted-quality-package"]["status"] == "NOT RUN"
    assert checks["release-authorization"]["status"] == "REQUIRES OWNER"
    if profile_kind == "new":
        assert checks["configuration"]["status"] == "PASS"
        assert not profile.exists()
    assert "synthetic content must not be read" not in json.dumps(report)


def test_beta_failures_are_safe_and_not_physical_passes(tmp_path, monkeypatch):
    from scripts import beta_preflight

    secret = "synthetic-private-marker"

    def fail(*args, **kwargs):
        raise ValueError(secret)

    monkeypatch.setattr(beta_preflight, "inspect_assets", fail)
    monkeypatch.setattr(beta_preflight, "inspect_versions", fail)
    monkeypatch.setattr(
        beta_preflight.subprocess,
        "check_output",
        lambda *a, **kw: "dirty" if "status" in a[0] else "b" * 40,
    )
    report = beta_preflight.collect(tmp_path)
    statuses = {row["id"]: row["status"] for row in report["checks"]}
    assert statuses["frontend"] == statuses["metadata"] == statuses["checkout"] == "FAIL"
    assert statuses["providers-devices"] == "NOT RUN"
    assert secret not in str(report)


def test_beta_command_requires_owner_even_with_green_files(monkeypatch, capsys):
    import json

    from scripts import beta_preflight

    monkeypatch.setattr(
        beta_preflight,
        "collect",
        lambda *args: {
            "checks": [{"id": "release", "status": "REQUIRES OWNER", "detail": "No approval"}]
        },
    )
    monkeypatch.setattr(sys, "argv", ["check_release", "--beta", "--json"])
    assert check_release.main() == 0
    assert json.loads(capsys.readouterr().out)["checks"][0]["status"] == "REQUIRES OWNER"


def test_proposed_beta_flags_use_existing_configuration_and_paths(tmp_path, monkeypatch):
    from sam_ambient.configuration import configure_namespace
    from sam_ambient.core.memory.store import default_memory_path
    from sam_ambient.supervisor.cli import _paths, _trusted_core_command, build_parser

    profile = tmp_path / "profile"
    root = profile / "workspace"
    root.mkdir(parents=True)
    for name in list(__import__("os").environ):
        if name.startswith("SAM_"):
            monkeypatch.delenv(name)
    for name, path in {
        "APPDATA": profile / "roaming",
        "LOCALAPPDATA": profile / "local",
        "XDG_CONFIG_HOME": profile / "config-home",
        "XDG_DATA_HOME": profile / "data-home",
    }.items():
        monkeypatch.setenv(name, str(path))
    config = profile / "beta.toml"
    config.write_text(
        "schema_version = 1\n"
        "[voice]\n"
        "stt_enabled = false\n"
        "tts_enabled = false\n"
        "[privacy]\n"
        "allow_cloud = false\n"
        "[capabilities]\n"
        "workspace_write = false\n"
        ""
    )
    argv = [
        "--root",
        str(root),
        "--config",
        str(config),
        "--no-voice",
        "--no-tts",
        "--port",
        "18765",
        "--ui-port",
        "18766",
        "--keep-model",
        "--keep-provider",
    ]
    args = build_parser().parse_args(argv)
    settings = configure_namespace(args, argv, supervisor=True)
    assert not settings.voice.stt_enabled and not settings.voice.tts_enabled
    assert not settings.privacy.allow_cloud and not settings.capabilities.workspace_write
    assert not settings.external.mcp_servers
    assert _paths(args) == (root, root / ".sam/state.db")
    assert default_memory_path().is_relative_to(profile)
    command = _trusted_core_command(args, root)
    assert "--no-voice" in command and "--no-tts" in command and str(root) in command
    assert not (root / ".sam").exists()


@pytest.mark.parametrize("metadata_ok", [True, False])
def test_beta_malformed_archives_never_escape_safe_status(tmp_path, monkeypatch, metadata_ok):
    import tarfile

    from scripts import beta_preflight

    def malformed(*args):
        raise tarfile.ReadError("synthetic private exception must not escape")

    monkeypatch.setattr(beta_preflight, "inspect_payload", malformed)
    monkeypatch.setattr(
        beta_preflight, "inspect_assets", lambda root: {"sourceDirtyAtBuild": False}
    )
    if metadata_ok:
        monkeypatch.setattr(
            beta_preflight, "inspect_versions", lambda root: {"pyproject": __version__}
        )
    monkeypatch.setattr(beta_preflight.subprocess, "check_output", lambda *a, **kw: "")
    report = beta_preflight.collect(tmp_path, dist=tmp_path / "dist")
    archive = next(row for row in report["checks"] if row["id"] == "archives")
    assert archive["status"] == ("FAIL" if metadata_ok else "NOT RUN")
    assert "synthetic private exception" not in str(report)
