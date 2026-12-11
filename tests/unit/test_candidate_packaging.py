import importlib.util
import shutil
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="Windows frozen companion resource contract")
def test_companion_includes_private_driver_and_license_inventory():
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "builder", root / "scripts/build_native_companion.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    resources = module.included_resources(root)
    driver = next(Path(source) for source, target in resources if target == "lib/playwright/driver")
    for name in (
        "node.exe",
        "LICENSE",
        "package/cli.js",
        "package/NOTICE",
        "package/ThirdPartyNotices.txt",
    ):
        assert (driver / name).is_file()
    for dependency in ("playwright", "pyee", "greenlet", "typing-extensions"):
        assert any(target.startswith(f"licenses/{dependency}-") for _, target in resources)


@pytest.mark.parametrize("change", ["missing", "extra", "changed", "identical"])
def test_native_package_embeds_exact_frozen_frontend(tmp_path, change):
    from scripts.check_frontend_assets import verify_companion_assets

    root = Path(__file__).resolve().parents[2]
    static = root / "src/sam_ambient/static"
    target = tmp_path / "lib/sam_ambient/static"
    shutil.copytree(static, target)
    entry = target / "index.html"
    if change == "missing":
        entry.unlink()
    elif change == "extra":
        (target / "stale.js").write_bytes(b"extra")
    elif change == "changed":
        entry.write_bytes(entry.read_bytes() + b" ")
    if change == "identical":
        verify_companion_assets(root, tmp_path)
    else:
        with pytest.raises(ValueError, match="frozen companion"):
            verify_companion_assets(root, tmp_path)
