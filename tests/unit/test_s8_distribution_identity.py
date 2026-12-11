"""Archive identity and installed-command mappings must match approved source."""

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
        "normalized-name",
        "reordered-commands",
        "wheel-name",
        "source-name",
        "duplicate-name",
        "retarget",
        "missing-entrypoints",
        "missing-command",
        "extra-command",
        "duplicate-command",
    ],
)
def test_distribution_identity_and_commands_match_source(tmp_path, monkeypatch, damage):
    fixture(tmp_path, monkeypatch, "none")
    wheel = tmp_path / f"dist/sam_ambient-{__version__}-py3-none-any.whl"
    with zipfile.ZipFile(wheel) as archive:
        files = {item.filename: archive.read(item) for item in archive.infolist()}
    metadata = f"sam_ambient-{__version__}.dist-info/METADATA"
    entrypoints = f"sam_ambient-{__version__}.dist-info/entry_points.txt"
    if damage == "normalized-name":
        files[metadata] = f"Name: SAM_AMBIENT\nVersion: {__version__}\n".encode()
    elif damage == "reordered-commands":
        files[entrypoints] = (
            b"[console_scripts]\r\nsam-supervisor=sam_ambient.supervisor.cli:main\r\n"
            b"sam-ambient = sam_ambient.launcher:main\r\nsam=sam_ambient.cli:main\r\n"
        )
    elif damage == "wheel-name":
        files[metadata] = f"Name: other-package\nVersion: {__version__}\n".encode()
    elif damage == "duplicate-name":
        files[metadata] = (
            f"Name: sam-ambient\nName: other-package\nVersion: {__version__}\n".encode()
        )
    elif damage == "missing-entrypoints":
        del files[entrypoints]
    elif damage in {
        "retarget",
        "missing-command",
        "extra-command",
        "duplicate-command",
    }:
        entries = (
            "[console_scripts]\nsam = sam_ambient.cli:main\n"
            "sam-ambient = sam_ambient.launcher:main\n"
            "sam-supervisor = sam_ambient.supervisor.cli:main\n"
        )
        if damage == "retarget":
            entries = entries.replace("sam = sam_ambient.cli:main", "sam = foreign_module:main")
        elif damage == "missing-command":
            entries = entries.replace("sam = sam_ambient.cli:main\n", "")
        elif damage == "extra-command":
            entries += "unexpected = foreign_module:main\n"
        else:
            entries += "sam = foreign_module:main\n"
        files[entrypoints] = entries.encode()
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    if damage == "source-name":
        source = tmp_path / f"dist/sam_ambient-{__version__}.tar.gz"
        with tarfile.open(source, "r:gz") as archive:
            files = {item.name: archive.extractfile(item).read() for item in archive.getmembers()}
        files[f"sam_ambient-{__version__}/PKG-INFO"] = (
            f"Name: other-package\nVersion: {__version__}\n".encode()
        )
        with tarfile.open(source, "w:gz") as archive:
            for name, data in files.items():
                item = tarfile.TarInfo(name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
    monkeypatch.setattr(sys, "argv", ["check_release", "--dist"])
    if damage in {"none", "normalized-name", "reordered-commands"}:
        assert check_release.main() == 0
    else:
        with pytest.raises(SystemExit, match="payload"):
            check_release.main()
