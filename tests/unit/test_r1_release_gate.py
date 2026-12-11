import io
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts import check_release

ROOT = Path(__file__).resolve().parents[2]


def test_quality_builds_and_verifies_current_frontend_before_python_owner_tests():
    quality = (ROOT / ".github/workflows/ci.yml").read_text().split("  package:")[0]
    assert quality.index("pnpm build") < quality.index("uv run pytest")
    assert quality.index("scripts/check_frontend_assets.py") < quality.index("uv run pytest")


@pytest.mark.parametrize(
    "problem",
    [
        None,
        "package",
        "uv-lock",
        "cargo-lock",
        "duplicate-uv",
        "duplicate-cargo",
        "missing-uv",
        "missing-cargo",
    ],
)
def test_plain_version_transition_reads_all_seven_project_files(tmp_path, problem):
    files = {
        "package": ("src/sam_ambient/__init__.py", '__version__ = "{version}"\n'),
        "pyproject": ("pyproject.toml", '[project]\nversion = "{version}"\n'),
        "uv-lock": ("uv.lock", '[[package]]\nname = "sam-ambient"\nversion = "{version}"\n'),
        "frontend": ("ui/package.json", '{{"version":"{version}"}}'),
        "tauri": ("ui/src-tauri/tauri.conf.json", '{{"version":"{version}"}}'),
        "cargo": ("ui/src-tauri/Cargo.toml", '[package]\nversion = "{version}"\n'),
        "cargo-lock": (
            "ui/src-tauri/Cargo.lock",
            '[[package]]\nname = "sam-native-shell"\nversion = "{version}"\n',
        ),
    }
    for key, (name, template) in files.items():
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        content = template.format(version="0.2.5" if key == problem else "0.3.0")
        if key.endswith("-lock") and problem == f"duplicate-{key.removesuffix('-lock')}":
            content += template.format(version="0.2.5")
        if key.endswith("-lock") and problem == f"missing-{key.removesuffix('-lock')}":
            content = "package = []\n"
        file.write_text(content)
    if problem:
        with pytest.raises(ValueError, match=r"versions differ|one lock record"):
            check_release.inspect_versions(tmp_path)
    else:
        assert check_release.inspect_versions(tmp_path) == dict.fromkeys(files, "0.3.0")


@pytest.mark.parametrize(
    "damage",
    [
        "none",
        "wheel-missing",
        "wheel-changed",
        "sdist-missing",
        "sdist-changed",
        "wheel-extra",
        "sdist-extra",
        "sdist-guide-missing",
        "sdist-guide-changed",
    ],
)
def test_dist_checks_package_static_bytes(tmp_path, monkeypatch, damage):
    for relative in [
        "src/sam_ambient/__init__.py",
        "pyproject.toml",
        "uv.lock",
        "ui/package.json",
        "ui/src-tauri/tauri.conf.json",
        "ui/src-tauri/Cargo.toml",
        "ui/src-tauri/Cargo.lock",
    ]:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    static = tmp_path / "src/sam_ambient/static/assets"
    static.mkdir(parents=True)
    guide = tmp_path / "docs/USER_GUIDE.md"
    guide.parent.mkdir()
    guide.write_text("Synthetic release guide.\n", encoding="utf-8")
    (static.parent / "index.html").write_text("synthetic-index")
    (static / "app.js").write_text("synthetic-inert-source")
    dist = tmp_path / "dist"
    dist.mkdir()
    version = check_release.inspect_versions(tmp_path)["pyproject"]
    with zipfile.ZipFile(dist / f"sam_ambient-{version}-py3-none-any.whl", "w") as archive:
        archive.write(tmp_path / "src/sam_ambient/__init__.py", "sam_ambient/__init__.py")
        if damage == "wheel-extra":
            archive.writestr("sam_ambient/static/assets/stale.js", "unexpected-old-bundle")
        archive.writestr(
            f"sam_ambient-{version}.dist-info/METADATA", f"Name: sam-ambient\nVersion: {version}\n"
        )
        archive.writestr(
            f"sam_ambient-{version}.dist-info/entry_points.txt",
            "[console_scripts]\nsam = sam_ambient.cli:main\n"
            "sam-ambient = sam_ambient.launcher:main\n"
            "sam-supervisor = sam_ambient.supervisor.cli:main\n",
        )
        for path in static.parent.rglob("*"):
            if path.is_file() and not (damage == "wheel-missing" and path.name == "index.html"):
                archive.writestr(
                    "sam_ambient/static/" + path.relative_to(static.parent).as_posix(),
                    b"wrong" if damage == "wheel-changed" else path.read_bytes(),
                )
    with tarfile.open(dist / f"sam_ambient-{version}.tar.gz", "w:gz") as archive:
        if damage == "sdist-extra":
            data = b"unexpected-old-bundle"
            extra = tarfile.TarInfo(f"sam_ambient-{version}/src/sam_ambient/static/assets/stale.js")
            extra.size = len(data)
            archive.addfile(extra, io.BytesIO(data))
        data = f"Name: sam-ambient\nVersion: {version}\n".encode()
        info = tarfile.TarInfo(f"sam_ambient-{version}/PKG-INFO")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        for path in static.parent.rglob("*"):
            if path.is_file() and not (damage == "sdist-missing" and path.name == "index.html"):
                data = b"wrong" if damage == "sdist-changed" else path.read_bytes()
                info = tarfile.TarInfo(
                    f"sam_ambient-{version}/src/sam_ambient/static/"
                    + path.relative_to(static.parent).as_posix()
                )
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        for name in (
            "docs/USER_GUIDE.md",
            "src/sam_ambient/__init__.py",
            "pyproject.toml",
            "uv.lock",
            "ui/package.json",
            "ui/src-tauri/tauri.conf.json",
            "ui/src-tauri/Cargo.toml",
            "ui/src-tauri/Cargo.lock",
        ):
            if name == "docs/USER_GUIDE.md" and damage == "sdist-guide-missing":
                continue
            data = (tmp_path / name).read_bytes()
            if name == "docs/USER_GUIDE.md" and damage == "sdist-guide-changed":
                data = b"stale release guide"
            info = tarfile.TarInfo(f"sam_ambient-{version}/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    monkeypatch.setattr(check_release, "__file__", str(tmp_path / "scripts/check_release.py"))
    monkeypatch.setattr(sys, "argv", ["check_release", "--dist"])
    if damage == "none":
        assert check_release.main() == 0
    else:
        expected = r"docs/USER_GUIDE\.md" if damage.startswith("sdist-guide-") else "static"
        with pytest.raises(SystemExit, match=expected):
            check_release.main()
