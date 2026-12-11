"""Read-only archive inventory and source parity; never extract or execute members."""

from __future__ import annotations

import configparser
import hashlib
import re
import stat
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

FORBIDDEN_PARTS = frozenset(
    {
        ".git",
        ".sam",
        ".tmp",
        ".venv",
        "node_modules",
        "__pycache__",
        ".env",
        ".package-smoke",
        "owner-ui-profile",
        "owner-ui-profile-chrome",
        "owner-backups",
        "private-evidence",
        "recovery",
    }
)
FORBIDDEN_SUFFIXES = (
    ".sqlite",
    ".sqlite3",
    ".db",
    ".db-wal",
    ".db-shm",
    ".log",
    ".jsonl",
    ".wav",
    ".mp3",
    ".gguf",
    ".safetensors",
    ".exe",
    ".dll",
    ".pyc",
    ".zip",
    ".tar",
    ".tar.gz",
    ".7z",
    ".pem",
    ".key",
    ".pfx",
    ".pcm",
)


def _safe_names(names: list[str]) -> None:
    if len(names) != len({name.rstrip("/").casefold() for name in names}):
        raise SystemExit("distribution payload has duplicated members")
    for name in names:
        parts = name.rstrip("/").split("/")
        if (
            not name
            or "\\" in name
            or ":" in name
            or any(not p or p.endswith((".", " ")) for p in parts)
            or any(
                p.casefold() in FORBIDDEN_PARTS or p.casefold().startswith(".env.") for p in parts
            )
            or name.casefold().endswith(FORBIDDEN_SUFFIXES)
        ):
            raise SystemExit("distribution payload contains an unsafe or private path")


def _verify_package_name(raw: bytes, expected: str) -> None:
    names = BytesParser().parsebytes(raw, headersonly=True).get_all("Name", [])

    def normalize(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).casefold()

    if len(names) != 1 or normalize(str(names[0])) != normalize(expected):
        raise SystemExit("distribution payload metadata package name missing or inconsistent")


def _entrypoint_groups(project: dict[str, object]) -> dict[str, dict[str, str]]:
    groups = {name: dict(entries) for name, entries in project.get("entry-points", {}).items()}
    for name, key in (("console_scripts", "scripts"), ("gui_scripts", "gui-scripts")):
        if project.get(key):
            groups[name] = dict(project[key])
    return groups


def _verify_entrypoints(raw: bytes, expected: dict[str, dict[str, str]]) -> None:
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=True)
    parser.optionxform = str
    try:
        parser.read_string(raw.decode("utf-8"))
        actual = {group: dict(parser.items(group, raw=True)) for group in parser.sections()}
    except (UnicodeError, configparser.Error) as error:
        raise SystemExit("wheel payload command metadata is malformed") from error
    if parser.defaults() or actual != expected:
        raise SystemExit("wheel payload installed commands differ from source configuration")


def verify_source_policy(names: list[str], include: list[str]) -> None:
    """Enforce a literal source-root policy independently of the archive builder."""
    _safe_names(names)
    roots = []
    named_files = set()
    for item in include:
        if not item.startswith("/") or re.search(r"[?*\[\]]", item):
            raise SystemExit("sdist payload source roots must be explicit")
        root = item[1:]
        _safe_names([root])
        category = root.casefold().split("/")[0]
        if category == "docs":
            if not root.endswith((".md", ".svg")):
                raise SystemExit("sdist payload requires named documentation files")
            named_files.add(root)
        elif category == "scripts":
            if not root.endswith((".py", ".ps1", ".sh", ".cmd", ".js", ".cpp")):
                raise SystemExit("sdist payload requires named tooling files")
            named_files.add(root)
        else:
            roots.append(root)
    for name in names:
        folded = name.casefold()
        if folded.split("/")[:2] == ["docs", "evidence"]:
            raise SystemExit("sdist payload contains excluded historical evidence")
        handoff = re.fullmatch(r"docs/handoff_s([0-9]+)[a-z0-9_-]*\.md", folded)
        if (handoff and int(handoff[1]) >= 29) or folded in {
            "docs/s30_preservation.md",
            "scripts/preserve_sam_checkpoints.ps1",
        }:
            raise SystemExit("sdist payload contains private coordination material")
        if (
            name != "PKG-INFO"
            and name not in named_files
            and not any(name == root or name.startswith(root + "/") for root in roots)
        ):
            raise SystemExit("sdist payload path is outside the configured source roots")


def verify_bundled_notices(expected: dict[str, bytes]) -> None:
    tauri_bundled = any(
        name.startswith("sam_ambient/static/")
        and name.endswith(".js")
        and b"__TAURI_INTERNALS__" in content
        for name, content in expected.items()
    )
    if tauri_bundled:
        notice = (
            expected.get("sam_ambient/THIRD_PARTY.md", b"")
            .partition(b"## Bundled Tauri JavaScript API notice")[2]
            .split(b"\n## ", 1)[0]
        )
        if (
            b"Tauri Apps Contributors" not in notice
            or b"Permission is hereby granted" not in notice
            or b"THE SOFTWARE IS PROVIDED" not in notice
        ):
            raise SystemExit("wheel payload Tauri JavaScript MIT notice is missing or incomplete")


def inspect_payload(root: Path, dist: Path, version: str) -> dict[str, object]:
    """Verify shipped runtime, legal/config inputs and bounded archive inventories."""
    from scripts.check_release import verify_metadata_version

    with (root / "pyproject.toml").open("rb") as stream:
        configuration = tomllib.load(stream)
        project = configuration["project"]
    expected_groups = _entrypoint_groups(project)
    expected = {
        path.relative_to(root / "src").as_posix(): path.read_bytes()
        for path in (root / "src/sam_ambient").rglob("*")
        if path.is_file() and not set(path.parts) & {"__pycache__"} and path.suffix != ".pyc"
    }
    for source, target in [
        ("THIRD_PARTY.md", "sam_ambient/THIRD_PARTY.md"),
        ("config/sam.example.toml", "sam_ambient/sam.example.toml"),
    ]:
        if (root / source).is_file():
            expected[target] = (root / source).read_bytes()
    verify_bundled_notices(expected)
    summary: dict[str, object] = {}
    for kind in ("wheel", "sdist"):
        path = dist / (
            f"sam_ambient-{version}-py3-none-any.whl"
            if kind == "wheel"
            else f"sam_ambient-{version}.tar.gz"
        )
        archive = zipfile.ZipFile(path) if kind == "wheel" else tarfile.open(path, "r:gz")
        with archive:
            if kind == "wheel":
                members = archive.infolist()
                names = [m.filename for m in members]
                sizes = {m.filename: m.file_size for m in members if not m.is_dir()}
                if any(stat.S_ISLNK(m.external_attr >> 16) for m in members):
                    raise SystemExit("distribution payload contains a link")

                def read(name, source=archive):
                    return source.read(name)
            else:
                members = archive.getmembers()
                names = [m.name for m in members]
                sizes = {m.name: m.size for m in members if m.isfile()}
                if any(not (m.isfile() or m.isdir()) for m in members):
                    raise SystemExit("distribution payload contains a non-regular member")

                def read(name, source=archive):
                    stream = source.extractfile(name)
                    if stream is None:
                        raise SystemExit("distribution payload file is unavailable")
                    return stream.read()

            _safe_names(names)
            metadata = (
                f"sam_ambient-{version}.dist-info/METADATA"
                if kind == "wheel"
                else f"sam_ambient-{version}/PKG-INFO"
            )
            if metadata not in sizes:
                raise SystemExit("distribution payload metadata missing")
            raw_metadata = read(metadata)
            verify_metadata_version(raw_metadata, version, kind)
            _verify_package_name(raw_metadata, project["name"])
            if kind == "wheel":
                entrypoints = f"sam_ambient-{version}.dist-info/entry_points.txt"
                if entrypoints not in sizes and expected_groups:
                    raise SystemExit("wheel payload installed commands missing")
                if entrypoints in sizes:
                    _verify_entrypoints(read(entrypoints), expected_groups)
            prefix = "" if kind == "wheel" else f"sam_ambient-{version}/"
            if kind == "sdist" and any(not name.startswith(prefix) for name in names):
                raise SystemExit("distribution payload has an unexpected root")
            if kind == "sdist":
                include = configuration["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
                verify_source_policy([name.removeprefix(prefix) for name in names], include)
            required = (
                dict(expected)
                if kind == "wheel"
                else {
                    "src/" + name: data
                    for name, data in expected.items()
                    if name not in {"sam_ambient/THIRD_PARTY.md", "sam_ambient/sam.example.toml"}
                }
            )
            if kind == "sdist":
                # Named source files are part of the payload contract as well as an allowlist.
                named_source = (item.removeprefix("/") for item in include)
                required_inputs = (
                    "THIRD_PARTY.md",
                    "config/sam.example.toml",
                    "pyproject.toml",
                    "uv.lock",
                    "scripts/check_release.py",
                    "scripts/check_frontend_assets.py",
                    "scripts/release_payload.py",
                    "scripts/beta_preflight.py",
                    "ui/package.json",
                    "ui/pnpm-lock.yaml",
                    "ui/build-provenance.mjs",
                    "ui/vite.config.ts",
                    "ui/src-tauri/tauri.conf.json",
                    "ui/src-tauri/Cargo.toml",
                    "ui/src-tauri/Cargo.lock",
                    "tests/integration/test_s16_preferences.py",
                    "ui/tests/conversation-faults.test.ts",
                    "Start Sam.cmd",
                    "Diagnose Sam.cmd",
                )
                for name in set(named_source).union(required_inputs):
                    if (root / name).is_file():
                        required[name] = (root / name).read_bytes()
            for name in ("LICENSE", "NOTICE"):
                if (root / name).is_file():
                    target = (
                        name
                        if kind == "sdist"
                        else f"sam_ambient-{version}.dist-info/licenses/{name}"
                    )
                    required[target] = (root / name).read_bytes()
            missing = set(required)
            # Follow physical archive order to avoid repeatedly rewinding a gzip sdist.
            for member_name in sizes:
                name = member_name.removeprefix(prefix)
                if name in required:
                    if read(member_name) != required[name]:
                        raise SystemExit(f"distribution payload changed: {name}")
                    missing.discard(name)
            if missing:
                raise SystemExit(f"distribution payload missing: {sorted(missing)[0]}")
            if kind == "wheel":
                metadata_root = f"sam_ambient-{version}.dist-info/"
                generated = {
                    metadata_root + name
                    for name in (
                        "METADATA",
                        "WHEEL",
                        "RECORD",
                        "entry_points.txt",
                        "top_level.txt",
                        "licenses/LICENSE",
                        "licenses/NOTICE",
                    )
                }
                if set(sizes) - set(expected) - generated:
                    raise SystemExit("wheel payload has an unexpected file outside the package")
                actual_package = {name for name in sizes if name.startswith("sam_ambient/")}
                if actual_package != set(expected):
                    raise SystemExit("wheel payload package inventory differs from source")
            else:
                actual_package = {
                    name.removeprefix(prefix + "src/")
                    for name in sizes
                    if name.startswith(prefix + "src/sam_ambient/")
                }
                source_package = {
                    name
                    for name in expected
                    if name not in {"sam_ambient/THIRD_PARTY.md", "sam_ambient/sam.example.toml"}
                }
                if actual_package != source_package:
                    raise SystemExit("sdist payload runtime inventory differs from source")
            evidence = {name: size for name, size in sizes.items() if "/docs/evidence/" in name}
            with path.open("rb") as stream:
                archive_digest = hashlib.file_digest(stream, "sha256").hexdigest()
            summary[kind] = {
                "sha256": archive_digest,
                "archive_bytes": path.stat().st_size,
                "file_count": len(sizes),
                "uncompressed_bytes": sum(sizes.values()),
                "evidence_files": len(evidence),
                "evidence_bytes": sum(evidence.values()),
                "largest_files": sorted(sizes.items(), key=lambda item: item[1], reverse=True)[:10],
                "inventory": dict(sorted(sizes.items())),
            }
    return summary
