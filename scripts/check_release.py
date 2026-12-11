"""Fail fast when source, frontend, or built distribution versions diverge."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

if __package__ in {None, ""}:
    checkout = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(checkout), str(checkout / "src")]


def verify_metadata_version(raw: bytes, version: str, kind: str) -> None:
    if BytesParser().parsebytes(raw, headersonly=True).get_all("Version", []) != [version]:
        raise SystemExit(f"{kind} metadata version mismatch or ambiguous Version headers")


def semver_for_package_version(version: str) -> str:
    """Map canonical Python release or release-candidate versions to npm/Cargo SemVer."""
    match = re.fullmatch(
        r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:rc(0|[1-9][0-9]*))?", version
    )
    if match is None:
        raise ValueError("Unsupported package release version")
    major, minor, patch, candidate = match.groups()
    release = f"{major}.{minor}.{patch}"
    return release if candidate is None else f"{release}-rc.{candidate}"


def lock_version(path: Path, name: str) -> str:
    with path.open("rb") as stream:
        versions = [
            package["version"]
            for package in tomllib.load(stream).get("package", [])
            if package["name"] == name
        ]
    if len(versions) != 1:
        raise ValueError(f"{path.name} must contain one lock record for {name}")
    return versions[0]


def inspect_versions(root: Path) -> dict[str, str]:
    package_source = root / "src/sam_ambient/__init__.py"
    module = ast.parse(package_source.read_text(encoding="utf-8"))
    assignments = [
        statement.value
        for statement in module.body
        if isinstance(statement, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "__version__"
            for target in statement.targets
        )
    ]
    if (
        len(assignments) != 1
        or not isinstance(assignments[0], ast.Constant)
        or not isinstance(assignments[0].value, str)
    ):
        raise ValueError("Package source must declare one literal __version__")
    package_version = assignments[0].value
    with (root / "pyproject.toml").open("rb") as stream:
        project_version = tomllib.load(stream)["project"]["version"]
    ui_version = json.loads((root / "ui/package.json").read_text(encoding="utf-8"))["version"]
    tauri_version = json.loads((root / "ui/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))[
        "version"
    ]
    with (root / "ui/src-tauri/Cargo.toml").open("rb") as stream:
        cargo_version = tomllib.load(stream)["package"]["version"]
    cargo_lock_version = lock_version(root / "ui/src-tauri/Cargo.lock", "sam-native-shell")
    uv_lock_version = lock_version(root / "uv.lock", "sam-ambient")
    versions = {
        "package": package_version,
        "pyproject": project_version,
        "uv-lock": uv_lock_version,
        "frontend": ui_version,
        "tauri": tauri_version,
        "cargo": cargo_version,
        "cargo-lock": cargo_lock_version,
    }
    semver = semver_for_package_version(project_version)
    if (
        package_version != project_version
        or uv_lock_version != project_version
        or any(
            version != semver
            for version in (ui_version, tauri_version, cargo_version, cargo_lock_version)
        )
    ):
        raise ValueError("Package, frontend and lockfile versions differ")
    return versions


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", action="store_true", help="Also inspect built distributions")
    parser.add_argument(
        "--dist-dir", type=Path, help="Distribution directory (default: checkout dist)"
    )
    parser.add_argument(
        "--beta",
        action="store_true",
        help="Read-only offline beta preparation checks; never starts Sam",
    )
    parser.add_argument(
        "--profile-root",
        type=Path,
        help="Proposed NEW .sam/beta-profiles/NAME directory; never created",
    )
    parser.add_argument(
        "--json", action="store_true", help="Machine-readable --beta report on stdout"
    )
    args = parser.parse_args()
    if args.beta and args.dist and args.dist_dir is None:
        parser.error("--beta --dist requires explicit --dist-dir")
    root = Path(__file__).resolve().parent.parent
    if args.beta:
        from scripts.beta_preflight import collect

        report = collect(root, args.profile_root, args.dist_dir if args.dist else None)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for item in report["checks"]:
                print(f"{item['status']}: {item['id']} â€” {item['detail']}")
        return int(any(item["status"] == "FAIL" for item in report["checks"]))
    if args.json or args.profile_root:
        parser.error("--json and --profile-root require --beta")
    try:
        versions = inspect_versions(root)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    project_version = versions["pyproject"]
    if args.dist:
        dist = args.dist_dir or root / "dist"
        wheel = dist / f"sam_ambient-{project_version}-py3-none-any.whl"
        source = dist / f"sam_ambient-{project_version}.tar.gz"
        if not wheel.is_file() or not source.is_file():
            raise SystemExit(f"missing distributions for {project_version}")
        with zipfile.ZipFile(wheel) as archive:
            expected = {
                "sam_ambient/static/" + path.relative_to(root / "src/sam_ambient/static").as_posix()
                for path in (root / "src/sam_ambient/static").rglob("*")
                if path.is_file()
            }
            actual = [
                name
                for name in archive.namelist()
                if name.startswith("sam_ambient/static/") and not name.endswith("/")
            ]
            if set(actual) != expected or len(actual) != len(expected):
                raise SystemExit("wheel static inventory missing, extra or duplicated")
            metadata = f"sam_ambient-{project_version}.dist-info/METADATA"
            if archive.namelist().count(metadata) != 1:
                raise SystemExit("wheel metadata missing or duplicated")
            verify_metadata_version(archive.read(metadata), project_version, "wheel")
            for path in (root / "src/sam_ambient/static").rglob("*"):
                if path.is_file():
                    name = (
                        "sam_ambient/static/"
                        + path.relative_to(root / "src/sam_ambient/static").as_posix()
                    )
                    if (
                        archive.namelist().count(name) != 1
                        or archive.read(name) != path.read_bytes()
                    ):
                        raise SystemExit(f"wheel static asset missing or changed: {name}")
        with tarfile.open(source, "r:gz") as archive:
            prefix = f"sam_ambient-{project_version}/src/sam_ambient/static/"
            expected = {
                prefix + path.relative_to(root / "src/sam_ambient/static").as_posix()
                for path in (root / "src/sam_ambient/static").rglob("*")
                if path.is_file()
            }
            actual = [
                member.name
                for member in archive.getmembers()
                if member.name.startswith(prefix) and not member.isdir()
            ]
            if set(actual) != expected or len(actual) != len(expected):
                raise SystemExit("sdist static inventory missing, extra or duplicated")
            metadata = f"sam_ambient-{project_version}/PKG-INFO"
            if archive.getnames().count(metadata) != 1:
                raise SystemExit("source distribution metadata missing or duplicated")
            member = archive.extractfile(metadata)
            if member is None:
                raise SystemExit("source distribution metadata unavailable")
            verify_metadata_version(member.read(), project_version, "source distribution")
            for path in (root / "src/sam_ambient/static").rglob("*"):
                if path.is_file():
                    name = f"sam_ambient-{project_version}/" + path.relative_to(root).as_posix()
                    if archive.getnames().count(name) != 1:
                        raise SystemExit(f"sdist static asset missing or duplicated: {name}")
                    member = archive.extractfile(name)
                    if member is None or member.read() != path.read_bytes():
                        raise SystemExit(f"sdist static asset changed: {name}")
    if args.dist:
        from scripts.release_payload import inspect_payload

        inspect_payload(root, dist, project_version)
    print(f"Sam release metadata: {project_version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
