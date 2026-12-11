"""Distribution scope retains build inputs while rejecting local development material."""

import tomllib
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from scripts.check_release import semver_for_package_version
from scripts.release_payload import verify_bundled_notices, verify_source_policy

ROOT = Path(__file__).resolve().parents[2]
SDIST = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["tool"]["hatch"][
    "build"
]["targets"]["sdist"]


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("docs/evidence/s18/verification.json", "historical evidence"),
        ("docs/evidence/s18/matched-comparison.jpg", "historical evidence"),
        ("Docs/Evidence/r3/frame.png", "historical evidence"),
        ("docs/evidence", "historical evidence"),
        ("historical-review.zip", "unsafe or private"),
        ("tests/fixtures/backup.tar.gz", "unsafe or private"),
        ("tests/fixtures/.env.local", "unsafe or private"),
        ("ui/owner-ui-profile/preferences.json", "unsafe or private"),
        ("src/sam_ambient/private.db", "unsafe or private"),
        ("tests/fixtures/developer.pem", "unsafe or private"),
        ("scripts/recovery/rebuild-owner-sequence.ps1", "unsafe or private"),
        ("scripts/owner_recovery_s43.ps1", "outside"),
        ("scripts/native/unreviewed-diagnostic.cpp", "outside"),
        ("ui/.tmp/beats.json", "unsafe or private"),
        ("docs/BETA_COORDINATION_NEXT.md", "outside"),
        ("docs/diagrams/new-unclassified.svg", "outside"),
        ("config/another.toml", "outside"),
        ("docs-notes/development.txt", "outside"),
    ],
)
def test_source_payload_rejects_history_and_private_artifacts(name, reason):
    with pytest.raises(SystemExit, match=reason):
        verify_source_policy([name], SDIST["include"])


def test_policy_allows_build_resources_fixtures_and_legal_notices():
    assert "/docs/evidence" in SDIST["exclude"]
    verify_source_policy(
        [
            "PKG-INFO",
            "src/sam_ambient/static/assets/app.js",
            "ui/src-tauri/icons/icon.ico",
            "ui/src/main.tsx",
            "docs/diagrams/sam-system-architecture.svg",
            "tests/fixtures/data.json",
            "LICENSE",
            "NOTICE",
            "THIRD_PARTY.md",
            "config/sam.example.toml",
            "Start Sam.cmd",
            ".github/workflows/ci.yml",
        ],
        SDIST["include"],
    )


@pytest.mark.parametrize(
    "name",
    [
        "docs/HANDOFF_S29.md",
        "docs/HANDOFF_S30.md",
        "docs/HANDOFF_S32.md",
        "docs/HANDOFF_S33.md",
        "docs/HANDOFF_S40.md",
        "docs/HANDOFF_S41.md",
        "docs/HANDOFF_S107A.md",
        "docs/S30_PRESERVATION.md",
        "scripts/preserve_sam_checkpoints.ps1",
    ],
)
def test_private_coordination_is_omitted_and_independently_rejected(name):
    assert any(fnmatchcase(f"/{name}", pattern) for pattern in SDIST["exclude"])
    with pytest.raises(SystemExit, match="private coordination"):
        verify_source_policy([name], SDIST["include"])
    with pytest.raises(SystemExit, match="private coordination"):
        verify_source_policy([name.upper()], SDIST["include"])


def test_case_colliding_paths_cannot_enter_a_windows_source_snapshot():
    with pytest.raises(SystemExit, match="duplicated"):
        verify_source_policy(["README.md", "readme.md"], SDIST["include"])


@pytest.mark.parametrize("policy", ["/**", "/", "/docs/*.md", "docs"])
def test_source_scope_must_use_explicit_nonempty_roots(policy):
    with pytest.raises(SystemExit, match="payload"):
        verify_source_policy(["PKG-INFO"], [policy])


@pytest.mark.parametrize("policy", ["/docs", "/docs/diagrams", "/docs/new-plan"])
def test_source_scope_cannot_reopen_documentation_directories(policy):
    with pytest.raises(SystemExit, match="named documentation"):
        verify_source_policy(["PKG-INFO"], [policy])


def test_source_scope_requires_named_tools_and_preserves_known_packaging_inputs():
    with pytest.raises(SystemExit, match="named tooling"):
        verify_source_policy(["PKG-INFO"], ["/scripts"])
    verify_source_policy(
        [
            "scripts/check_release.py",
            "scripts/package_native.ps1",
            "scripts/native/full_apm_probe.cpp",
        ],
        SDIST["include"],
    )


def test_named_documentation_input_does_not_authorize_descendants():
    with pytest.raises(SystemExit, match="outside"):
        verify_source_policy(["docs/GETTING_STARTED.md/copy"], SDIST["include"])


@pytest.mark.parametrize(("version", "semver"), [("0.2.5", "0.2.5"), ("0.2.6rc1", "0.2.6-rc.1")])
def test_release_and_candidate_versions_have_canonical_cross_tool_forms(version, semver):
    assert semver_for_package_version(version) == semver


@pytest.mark.parametrize("version", ["0.2.6-rc.1", "v0.2.6", "0.2.6rc01", "0.2.6.dev1"])
def test_release_version_policy_rejects_other_python_forms(version):
    with pytest.raises(ValueError, match="version"):
        semver_for_package_version(version)


def test_bundled_tauri_requires_its_mit_notice_in_addition_to_react():
    asset = "sam_ambient/static/assets/app.js"
    notice = "sam_ambient/THIRD_PARTY.md"
    verify_bundled_notices({asset: b"plain frontend"})
    with pytest.raises(SystemExit, match="Tauri JavaScript MIT notice"):
        verify_bundled_notices(
            {asset: b"window.__TAURI_INTERNALS__", notice: b"generic React notice"}
        )
    verify_bundled_notices(
        {asset: b"window.__TAURI_INTERNALS__", notice: (ROOT / "THIRD_PARTY.md").read_bytes()}
    )
