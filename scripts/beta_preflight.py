"""File-only beta readiness; no provider/device/application imports or startup."""

from __future__ import annotations

import importlib.metadata
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from scripts.check_frontend_assets import inspect_assets
from scripts.check_release import inspect_versions
from scripts.release_payload import inspect_payload


def _linked_ancestor(path: Path) -> bool:
    # Inspect from the volume root down: never probe a child through a known link.
    return any(p.is_symlink() or p.is_junction() for p in reversed((path, *path.parents)))


def proposed_profile(root: Path, path: Path) -> bool:
    """Deny uninspectable roots without propagating private filesystem error text."""
    try:
        return _proposed_profile(root, path)
    except (OSError, ValueError):
        return False


def _proposed_profile(root: Path, path: Path) -> bool:
    """Only a new, contained named profile can be declared safe for preparation."""
    base = root.resolve() / ".sam/beta-profiles"
    candidate = path.absolute()
    reserved = {"CON", "PRN", "AUX", "NUL"} | {
        prefix + str(i) for prefix in ("COM", "LPT") for i in range(1, 10)
    }
    if (
        candidate.parent != base
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", candidate.name)
        or candidate.name.upper() in reserved
        or _linked_ancestor(candidate)
        or candidate.exists()
        or (root / ".sam/state.db").exists()
        or (root / ".sam/owner-ui-profile").exists()
    ):
        return False
    try:
        resolved = Path(os.path.abspath(candidate))
        for key in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "SAM_ROOT"):
            if value := os.environ.get(key):
                if value.replace(chr(92), "/").startswith("//"):
                    return False
                live = Path(os.path.abspath(value))
                if live.drive.casefold() != base.drive.casefold() or _linked_ancestor(live):
                    return False
                if resolved == live or resolved in live.parents or live in resolved.parents:
                    return False
    except (OSError, ValueError):
        return False
    return True


def collect(root: Path, profile: Path | None = None, dist: Path | None = None) -> dict[str, object]:
    checks: list[dict[str, str]] = []
    facts: dict[str, object] = {"python": platform.python_version()}

    def add(identity: str, status: str, detail: str) -> None:
        checks.append({"id": identity, "status": status, "detail": detail})

    try:
        env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(root), "-c", "core.fsmonitor=false", *args],
                env=env,
                timeout=5,
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()

        facts["head"] = git("rev-parse", "HEAD")
        dirty = bool(git("status", "--porcelain"))
        add(
            "checkout",
            "FAIL" if dirty else "PASS",
            "Checkout contains local edits"
            if dirty
            else "Exact local HEAD and clean checkout verified",
        )
    except (OSError, subprocess.SubprocessError):
        add("checkout", "FAIL", "Cannot establish exact repository identity")
    try:
        assets = inspect_assets(root)
        facts["frontend"] = assets
        add(
            "frontend",
            "FAIL" if assets["sourceDirtyAtBuild"] else "PASS",
            "Current input fingerprint, index, manifest and assets verified",
        )
    except (OSError, ValueError, KeyError, TypeError):
        add("frontend", "FAIL", "Frontend assets missing or inconsistent; rebuild current source")
    try:
        versions = inspect_versions(root)
        facts["versions"] = versions
        add(
            "metadata",
            "PASS",
            "Python/frontend/native and lockfile versions agree; not release approval",
        )
    except (OSError, ValueError, KeyError, StopIteration):
        add("metadata", "FAIL", "Version metadata missing or inconsistent")
        versions = None
    add(
        "python",
        "PASS" if sys.version_info >= (3, 12) else "FAIL",
        "Python 3.12 or later is required",
    )
    overrides = sum(key.startswith("SAM_") for key in os.environ)
    add(
        "inherited-overrides",
        "FAIL" if overrides else "PASS",
        "Inherited SAM_* overrides must be cleared in a disposable shell; values are omitted"
        if overrides
        else "No inherited SAM_* overrides",
    )
    facts["inherited_override_count"] = overrides
    facts["candidate_identity"] = {
        "git_head": facts.get("head"),
        "frontend_digest": facts.get("frontend", {}).get("sourceDigestSha256Lf"),
        "package_version": versions.get("pyproject") if versions else None,
    }
    dependencies = {}
    for name in (
        "httpx",
        "websockets",
        "playwright",
        "langdetect",
        "sounddevice",
        "webrtcvad-wheels",
    ):
        try:
            dependencies[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            dependencies[name] = None
    facts["dependencies"] = dependencies
    add(
        "installed-dependencies",
        "PASS" if all(dependencies.values()) else "FAIL",
        "Installed distribution metadata only; no module/device/provider initialization",
    )
    browser = any(
        shutil.which(n) for n in ("msedge", "chrome", "chromium", "microsoft-edge", "google-chrome")
    )
    if os.name == "nt":
        browser |= any(
            (Path(os.environ.get(variable, "")) / relative).is_file()
            for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
            if os.environ.get(variable)
            for relative in (
                "Microsoft/Edge/Application/msedge.exe",
                "Google/Chrome/Application/chrome.exe",
            )
        )
    add(
        "browser-executable",
        "PASS" if browser else "NOT RUN",
        "Installed executable path presence only; driver launch and owner window are NOT RUN"
        if browser
        else "No supported browser found at known paths; install/launch is not attempted",
    )
    facts["build-tools-present"] = {
        name: bool(shutil.which(name)) for name in ("git", "node", "uv")
    }
    if profile is None:
        add(
            "profile-plan",
            "NOT RUN",
            "Provide a new .sam/beta-profiles/NAME via --profile-root; nothing is created",
        )
    elif not proposed_profile(root, profile):
        add(
            "profile-plan",
            "FAIL",
            "Profile must be a NEW named direct child of .sam/beta-profiles "
            "without links, reserved aliases or live profile/workspace overlap",
        )
    else:
        facts["profile"] = profile.absolute().relative_to(root.resolve()).as_posix()
        facts["beta_plan"] = {
            "workspace": facts["profile"] + "/workspace",
            "appdata": facts["profile"] + "/roaming",
            "local_appdata": facts["profile"] + "/local",
            "xdg_config": facts["profile"] + "/config-home",
            "xdg_data": facts["profile"] + "/data-home",
            "required_flags": ["--no-voice", "--no-tts"],
            "capture_enabled": False,
            "spoken_output_enabled": False,
            "external_model_services_shared": True,
            "created": False,
            "assumption": (
                "Planned effective values require the documented clean shell/config; no launch"
            ),
        }
        add(
            "profile-plan",
            "PASS",
            "New contained path only; future launch must redirect "
            "APPDATA/LOCALAPPDATA and XDG paths, clear inherited SAM_* "
            "and use explicit typed-first config",
        )
        try:
            from sam_ambient.configuration import load_settings

            isolated = {
                "APPDATA": str(profile / "roaming"),
                "LOCALAPPDATA": str(profile / "local"),
                "XDG_CONFIG_HOME": str(profile / "config-home"),
                "XDG_DATA_HOME": str(profile / "data-home"),
            }
            settings = load_settings(
                project_root=profile / "workspace",
                explicit_path=root / "config/sam.example.toml",
                environment=isolated,
            )
            if (
                settings.privacy.allow_cloud
                or settings.capabilities.workspace_write
                or settings.external.mcp_servers
            ):
                raise ValueError("Unsafe beta template")
            add(
                "configuration",
                "PASS",
                f"Example validates schema {settings.schema_version} through production loader "
                "with isolated paths; no personal config read",
            )
        except (OSError, ValueError):
            add("configuration", "FAIL", "Example configuration fails safe isolated validation")
    if dist is None:
        add(
            "archives",
            "NOT RUN",
            "Use --beta --dist --dist-dir PATH to inspect existing scratch "
            "archives without building or installing",
        )
    elif versions is not None:
        try:
            facts["archives"] = inspect_payload(root, dist, versions["pyproject"])
            add(
                "archives",
                "PASS",
                "Existing archives match source payload; no installation/publication",
            )
        except (OSError, ValueError, SystemExit, KeyError, tarfile.TarError, zipfile.BadZipFile):
            add(
                "archives",
                "FAIL",
                "Archive inventory/source parity failed; run --dist for focused diagnostics",
            )
    else:
        add("archives", "NOT RUN", "Metadata failed; archive identity cannot be established")
    for identity, detail in (
        (
            "profile-launch",
            "Profile is planned only; no directory/database/settings were initialized",
        ),
        (
            "providers-devices",
            "No model service, provider, microphone, speaker, native speech or network probe",
        ),
        ("windows-owner-ui", "No rendered layout/focus/IME/owner acceptance on this HEAD"),
        (
            "hosted-quality-package",
            "Exact-head Windows/Ubuntu Quality and dependent Package smoke not executed",
        ),
        (
            "native-acoustic-gpu",
            "Native cleanup/code-3, physical speech and internal material GPU "
            "gates remain separate",
        ),
    ):
        add(identity, "NOT RUN", detail)
    add(
        "release-authorization",
        "REQUIRES OWNER",
        "Scope/version/disclosures and publication require explicit approval; "
        "local PASS is not authorization",
    )
    return {
        "schema": 1,
        "read_only": True,
        "release_authorized": False,
        "facts": facts,
        "checks": checks,
    }
