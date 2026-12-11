import io
import sys
import tarfile
import zipfile

import pytest

from sam_ambient import __version__
from scripts import check_release
from tests.unit.test_r1_release_gate import test_dist_checks_package_static_bytes as build_fixture


@pytest.mark.parametrize(
    "damage", ["wheel-prefix", "wheel-duplicate-version", "sdist-wrong", "sdist-missing-version"]
)
def test_wrong_archive_version_is_rejected(tmp_path, monkeypatch, damage):
    build_fixture(tmp_path, monkeypatch, "none")
    if damage.startswith("wheel"):
        path = tmp_path / f"dist/sam_ambient-{__version__}-py3-none-any.whl"
        with zipfile.ZipFile(path) as archive:
            files = [(item.filename, archive.read(item)) for item in archive.infolist()]
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in files:
                if name.endswith("/METADATA"):
                    data = (
                        f"Version: {__version__}0\n"
                        if damage == "wheel-prefix"
                        else f"Version: {__version__}\nVersion: 9.9.9\n"
                    ).encode()
                archive.writestr(name, data)
    else:
        path = tmp_path / f"dist/sam_ambient-{__version__}.tar.gz"
        with tarfile.open(path, "r:gz") as archive:
            files = [(item.name, archive.extractfile(item).read()) for item in archive.getmembers()]
        with tarfile.open(path, "w:gz") as archive:
            for name, data in files:
                if name.endswith("/PKG-INFO"):
                    data = (
                        b"Version: 9.9.9\n" if damage == "sdist-wrong" else b"Name: sam-ambient\n"
                    )
                item = tarfile.TarInfo(name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
    monkeypatch.setattr(sys, "argv", ["check_release", "--dist"])
    with pytest.raises(SystemExit, match="metadata"):
        check_release.main()
