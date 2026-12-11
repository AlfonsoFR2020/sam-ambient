import asyncio
import os
import stat
import subprocess
from pathlib import Path

import pytest

from sam_ambient.core.tools import workspace_read
from sam_ambient.core.tools.filesystem import (
    AuthorizedPaths,
    AuthorizedRoot,
    FilesListTool,
    FilesReadTool,
    FilesSearchTool,
    FilesStatTool,
    PathAuthorizationError,
)
from sam_ambient.core.tools.models import ToolError
from sam_ambient.core.turns import CancellationToken, OperationCancelled


def authorized_paths(root: Path) -> AuthorizedPaths:
    return AuthorizedPaths((AuthorizedRoot("workspace", root),))


def run_tool(tool, arguments: dict[str, object]):
    return asyncio.run(tool.execute(arguments, CancellationToken("file-tool-test")))


def test_authorized_listing_is_bounded_and_excludes_hidden_entries(tmp_path: Path) -> None:
    (tmp_path / "alpha.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "beta.txt").write_text("beta", encoding="utf-8")
    (tmp_path / ".private").write_text("secret", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "child.txt").write_text("child", encoding="utf-8")

    result = run_tool(
        FilesListTool(authorized_paths(tmp_path)),
        {"root": "workspace", "depth": 1, "max_entries": 2},
    )

    assert result.truncated is True
    entries = result.data["entries"]
    assert len(entries) == 2
    assert all(not entry["name"].startswith(".") for entry in entries)
    assert all(set(entry) == {"name", "path", "kind", "size", "modified_ms"} for entry in entries)


def test_unknown_root_and_parent_traversal_are_rejected(tmp_path: Path) -> None:
    paths = authorized_paths(tmp_path)

    with pytest.raises(PathAuthorizationError, match="unauthorized"):
        paths.resolve("owner-home", ".")
    with pytest.raises(PathAuthorizationError, match="parent traversal"):
        paths.resolve("workspace", "nested/../../outside.txt", must_exist=False)


def test_absolute_path_is_rejected_before_filesystem_access(tmp_path: Path) -> None:
    paths = authorized_paths(tmp_path)
    outside = (tmp_path.parent / "outside.txt").resolve()

    with pytest.raises(PathAuthorizationError, match="absolute"):
        paths.resolve("workspace", str(outside), must_exist=False)


@pytest.mark.skipif(os.name != "nt", reason="Windows path namespaces are platform-specific")
@pytest.mark.parametrize(
    "unsafe_path",
    (
        r"C:\Windows\System32",
        r"C:Windows\System32",
        r"\Windows\System32",
        r"\\server\share\secret.txt",
        r"//server/share/secret.txt",
        r"\\?\C:\Windows\System32",
        r"\\?\UNC\server\share\secret.txt",
        r"\\.\pipe\sam",
        r"\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopy1\secret.txt",
    ),
)
def test_windows_absolute_unc_and_device_namespace_paths_are_rejected(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    paths = authorized_paths(tmp_path)

    with pytest.raises(PathAuthorizationError, match=r"absolute|escapes"):
        paths.resolve("workspace", unsafe_path, must_exist=False)


@pytest.mark.skipif(os.name != "nt", reason="Windows filename rules are platform-specific")
@pytest.mark.parametrize(
    "unsafe_path",
    (
        "document.txt:private-stream",
        "NUL",
        "nul.txt",
        "CON",
        "PRN.log",
        "AUX",
        "COM1.txt",
        "LPT9",
        "file.txt.",
        "file.txt ",
        "folder.\\file.txt",
        "folder \\file.txt",
        "bad<name.txt",
        "bad|name.txt",
        "bad?name.txt",
        "bad*name.txt",
        "bad\nname.txt",
    ),
)
def test_windows_malformed_reserved_and_alternate_stream_paths_are_rejected(
    tmp_path: Path,
    unsafe_path: str,
) -> None:
    paths = authorized_paths(tmp_path)

    with pytest.raises(PathAuthorizationError):
        paths.resolve("workspace", unsafe_path, must_exist=False)


def test_symlink_sibling_prefix_escape_is_rejected_when_supported(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "root-secrets"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("outside", encoding="utf-8")
    link = root / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlink creation is unavailable on this platform: {error}")

    paths = authorized_paths(root)
    with pytest.raises(PathAuthorizationError, match="escapes"):
        paths.resolve("workspace", "escape/secret.txt")


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows-specific")
def test_windows_junction_escape_is_rejected_without_following_reparse_target(
    tmp_path: Path,
) -> None:
    root = tmp_path / "allowed"
    outside = tmp_path / "allowed-secrets"
    junction = root / "escape"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("outside", encoding="utf-8")

    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        pytest.skip(f"junction creation is unavailable: {completed.stderr.strip()}")

    try:
        paths = authorized_paths(root)
        with pytest.raises(PathAuthorizationError, match="escapes"):
            paths.resolve("workspace", "escape/secret.txt")
    finally:
        os.rmdir(junction)


def test_file_read_honors_line_and_byte_bounds(tmp_path: Path) -> None:
    target = tmp_path / "notes.txt"
    target.write_text("first line\nsecond line\nthird line\n", encoding="utf-8")
    tool = FilesReadTool(authorized_paths(tmp_path))

    line_bounded = run_tool(
        tool,
        {"root": "workspace", "path": "notes.txt", "max_bytes": 1_000, "max_lines": 2},
    )
    byte_bounded = run_tool(
        tool,
        {"root": "workspace", "path": "notes.txt", "max_bytes": 5, "max_lines": 20},
    )

    assert line_bounded.truncated is True
    assert line_bounded.data["content"].replace("\r\n", "\n") == "first line\nsecond line\n"
    assert line_bounded.data["lines_returned"] == 2
    assert byte_bounded.truncated is True
    assert byte_bounded.data["content"] == "first"
    assert byte_bounded.data["bytes_sampled"] == 5


def test_binary_file_is_identified_without_exposing_content(tmp_path: Path) -> None:
    (tmp_path / "image.bin").write_bytes(b"GIF89a\x00not-text\xff")

    result = run_tool(
        FilesReadTool(authorized_paths(tmp_path)),
        {"root": "workspace", "path": "image.bin"},
    )

    assert result.data["binary"] is True
    assert result.data["content"] is None
    assert result.data["bytes_sampled"] == len(b"GIF89a\x00not-text\xff")


def test_large_file_read_reports_explicit_truncation(tmp_path: Path) -> None:
    (tmp_path / "large.txt").write_text("x" * 10_000, encoding="utf-8")

    result = run_tool(
        FilesReadTool(authorized_paths(tmp_path)),
        {"root": "workspace", "path": "large.txt", "max_bytes": 128},
    )

    assert result.truncated is True
    assert len(result.data["content"]) == 128
    assert result.data["file_size"] == 10_000


def test_recursive_search_bounds_matches_excerpts_and_files(tmp_path: Path) -> None:
    for directory_name in ("a", "b"):
        directory = tmp_path / directory_name
        directory.mkdir()
        for index in range(3):
            (directory / f"{index}.txt").write_text(
                f"prefix {'z' * 100} needle suffix\nneedle again\n",
                encoding="utf-8",
            )

    result = run_tool(
        FilesSearchTool(authorized_paths(tmp_path), max_files=4),
        {
            "root": "workspace",
            "query": "needle",
            "max_matches": 3,
            "excerpt_chars": 30,
        },
    )

    assert result.truncated is True
    assert len(result.data["matches"]) == 3
    assert result.data["files_scanned"] <= 4
    assert all(len(match["excerpt"]) <= 32 for match in result.data["matches"])
    assert all(match["path"].endswith(".txt") for match in result.data["matches"])


def test_inspect_reports_metadata_and_read_returns_selected_lines(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_bytes(b"first\nsecond\nthird\nfourth\n")
    paths = authorized_paths(tmp_path)
    arguments = {"root": "workspace", "path": "notes.txt"}

    metadata = run_tool(FilesStatTool(paths), arguments).data
    assert metadata["kind"] == "file" and metadata["size"] == 26
    assert metadata["path"] == "notes.txt" and "content" not in metadata

    result = run_tool(FilesReadTool(paths), {**arguments, "start_line": 2, "max_lines": 2})
    assert result.data["content"] == "second\nthird\n"
    assert result.data["start_line"] == 2 and result.data["lines_returned"] == 2
    assert result.truncated is True


def test_search_followups_require_original_file_observation(tmp_path: Path) -> None:
    filename = tmp_path / "notes.txt"
    filename.write_text("first\nneedle\n", encoding="utf-8")
    paths = authorized_paths(tmp_path)
    root = {"root": "workspace"}
    match = run_tool(FilesSearchTool(paths), {**root, "query": "needle"}).data["matches"][0]
    args = {**root, "path": match["path"], "observation": match["observation"]}
    assert run_tool(FilesStatTool(paths), args).data["kind"] == "file"
    assert "needle" in run_tool(FilesReadTool(paths), {**args, "start_line": 2}).data["content"]
    other = tmp_path / "other.txt"
    other.write_text("first\nneedle\n", encoding="utf-8")
    with pytest.raises(ToolError, match="observation is stale"):
        run_tool(FilesReadTool(paths), {**args, "path": "other.txt"})
    other.replace(filename)
    for tool in (FilesStatTool(paths), FilesReadTool(paths)):
        with pytest.raises(ToolError, match="observation is stale"):
            run_tool(tool, args)


def test_registered_root_identity_does_not_follow_a_replacement_directory(tmp_path: Path) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    paths = authorized_paths(root)
    root.rename(tmp_path / "retired")
    root.mkdir()
    (root / "outside.txt").write_text("private needle", encoding="utf-8")

    for tool, arguments in (
        (FilesListTool(paths), {}),
        (FilesReadTool(paths), {"path": "outside.txt"}),
        (FilesStatTool(paths), {"path": "outside.txt"}),
        (FilesSearchTool(paths), {"query": "needle"}),
    ):
        with pytest.raises(PathAuthorizationError, match="identity"):
            run_tool(tool, {"root": "workspace", **arguments})


def test_metadata_and_read_reject_hard_link_aliases_and_search_skips_them(tmp_path: Path) -> None:
    root, external = tmp_path / "workspace", tmp_path / "external.txt"
    root.mkdir()
    external.write_text("private needle", encoding="utf-8")
    try:
        os.link(external, root / "alias.txt")
    except OSError as error:
        pytest.skip(f"hard link fixtures are unavailable: {error}")
    paths = authorized_paths(root)
    arguments = {"root": "workspace", "path": "alias.txt"}

    for tool in (FilesStatTool(paths), FilesReadTool(paths)):
        with pytest.raises(PathAuthorizationError, match="link"):
            run_tool(tool, arguments)
    result = run_tool(FilesSearchTool(paths), {"root": "workspace", "query": "needle"})
    assert result.data["matches"] == []


def test_read_rejects_even_a_symlink_to_another_workspace_file(tmp_path: Path) -> None:
    target = tmp_path / "note.txt"
    target.write_text("inside", encoding="utf-8")
    try:
        (tmp_path / "alias.txt").symlink_to(target)
    except OSError as error:
        pytest.skip(f"symlink creation is unavailable on this platform: {error}")
    paths = authorized_paths(tmp_path)
    with pytest.raises(PathAuthorizationError, match="link"):
        run_tool(FilesReadTool(paths), {"root": "workspace", "path": "alias.txt"})


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse flags are platform-specific")
def test_workspace_tools_reject_a_reparse_handle_before_opening_a_child(tmp_path, monkeypatch):
    (tmp_path / "escape").mkdir()
    (tmp_path / "escape" / "note.txt").write_bytes(b"outside")
    paths = authorized_paths(tmp_path)
    kernel = workspace_read._kernel
    create_file = kernel.CreateFileW
    get_information = kernel.GetFileInformationByHandleEx
    opened = {}

    def create(path, *arguments):
        handle = create_file(path, *arguments)
        opened[handle] = path
        return handle

    def information(handle, info_class, attributes, length):
        result = get_information(handle, info_class, attributes, length)
        if opened[handle].endswith("\\escape"):
            attributes[0] |= stat.FILE_ATTRIBUTE_REPARSE_POINT
        return result

    monkeypatch.setattr(kernel, "CreateFileW", create)
    monkeypatch.setattr(kernel, "GetFileInformationByHandleEx", information)
    for tool in (FilesReadTool(paths), FilesStatTool(paths)):
        with pytest.raises(PathAuthorizationError, match="reparse point"):
            run_tool(tool, {"root": "workspace", "path": "escape/note.txt"})
    assert not any(path.endswith("\\note.txt") for path in opened.values())


def test_search_uses_one_total_byte_budget_across_files(tmp_path: Path) -> None:
    (tmp_path / "first.txt").write_bytes(b"1234\n")
    (tmp_path / "second.txt").write_bytes(b"needle\n")
    result = run_tool(
        FilesSearchTool(authorized_paths(tmp_path), max_total_bytes=8),
        {"root": "workspace", "query": "needle"},
    )
    assert result.truncated is True
    assert result.data["matches"] == []
    assert result.data["bytes_scanned"] == 5


def test_search_reports_source_columns_after_casefold_expansion(tmp_path: Path) -> None:
    (tmp_path / "unicode.txt").write_text("Straße Needle", encoding="utf-8")
    result = run_tool(
        FilesSearchTool(authorized_paths(tmp_path)), {"root": "workspace", "query": "needle"}
    )
    assert result.data["matches"][0]["column"] == 8


def test_cancelled_search_does_not_probe_the_target(tmp_path: Path) -> None:
    token = CancellationToken("workspace-search-cancel")
    token.cancel("owner retired")
    with pytest.raises(OperationCancelled, match="owner retired"):
        asyncio.run(
            FilesSearchTool(authorized_paths(tmp_path)).execute(
                {"root": "workspace", "path": "missing", "query": "needle"}, token
            )
        )
