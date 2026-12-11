import asyncio
import json

import pytest

from sam_ambient.core.owner import OwnerConnection
from sam_ambient.core.protocol import EventType
from sam_ambient.core.tools.filesystem import (
    AuthorizedPaths,
    AuthorizedRoot,
    FilesCompareTool,
    FilesReadTool,
    WorkspaceReadResult,
)
from sam_ambient.core.tools.models import ToolError
from sam_ambient.core.tools.registry import ToolRegistry
from sam_ambient.core.turns import CancellationToken, OperationCancelled
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from tests.unit.test_cli import FakeProvider
from tests.unit.test_console_preview import dispatch, wait_for_state

TEST_SCOPE = "disposable-owner:0"


async def receipt(reader, path, *, start_line=1, max_lines=40, max_bytes=2048):
    result = await reader.execute(
        {
            "root": "workspace",
            "path": path,
            "start_line": start_line,
            "max_lines": max_lines,
            "max_bytes": max_bytes,
        },
        CancellationToken(),
    )
    assert isinstance(result, WorkspaceReadResult)
    assert "comparison_observation" not in result.data
    assert result.comparison_observation is not None
    stored = result.comparison_observation
    return {
        "path": path,
        **stored,
        "token": reader.paths.owner_comparison_token(str(stored["token"]), TEST_SCOPE),
    }


def test_compare_uses_only_two_explicit_read_windows_and_keeps_diff_untrusted(tmp_path):
    async def run():
        (tmp_path / "first.txt").write_text("Skip this\nshared\nold\nOutside first\n")
        (tmp_path / "second.txt").write_text("Skip this too\nshared\nnew\nOutside second\n")
        runtime = SamRuntime(FakeProvider(), RuntimeConfig(tmp_path))
        owner = OwnerConnection(runtime.bridge.owner, runtime.session_id)
        events = await runtime.events.subscribe()
        try:

            async def observed(path, request_id, sequence):
                reply = await dispatch(
                    runtime,
                    "control.capability.execute",
                    request_id,
                    {
                        "capability": "files.read",
                        "sequence": sequence,
                        "arguments": {
                            "root": "workspace",
                            "path": path,
                            "start_line": 2,
                            "max_lines": 2,
                        },
                    },
                    owner,
                )
                assert reply.type == EventType.CONTROL_ACKNOWLEDGED
                read = (await wait_for_state(events, request_id, "completed"))["result"]
                return {"path": path, **read["comparison_observation"]}

            left = await observed("first.txt", "read-left", 1)
            right = await observed("second.txt", "read-right", 2)
            assert "files.compare" not in {
                schema.name for schema in runtime.tools.provider_schemas()
            }
            request = {
                "capability": "files.compare",
                "sequence": 3,
                "arguments": {"left": left, "right": right},
            }
            guest = await dispatch(runtime, "control.capability.execute", "guest", request)
            assert guest.type == EventType.CONTROL_REJECTED
            acknowledged = await dispatch(
                runtime,
                "control.capability.execute",
                "compare",
                request,
                owner,
            )
            assert acknowledged.type == EventType.CONTROL_ACKNOWLEDGED
            terminal = await wait_for_state(events, "compare", "completed")
            result = terminal["result"]
            assert result["left"] == {"path": "first.txt", "start_line": 2, "lines": 2}
            assert result["right"]["path"] == "second.txt"
            assert "-old\n+new\n" in result["diff"]
            assert "Skip this" not in result["diff"] and "Outside" not in result["diff"]
            assert terminal["truncated"]
            assert terminal["content_trust"] == "untrusted_data"
            assert "workspace_attachment" not in terminal
            other_owner = OwnerConnection(runtime.bridge.owner, runtime.session_id)
            await dispatch(
                runtime,
                "control.capability.execute",
                "new-connection",
                {**request, "sequence": 1},
                other_owner,
            )
            other = await wait_for_state(events, "new-connection", "failed")
            assert "stale" in other["error"] and "result" not in other
            runtime.capability_authority.revoke()
            await dispatch(
                runtime,
                "control.capability.execute",
                "retired",
                {**request, "sequence": 4},
                owner,
            )
            retired = await wait_for_state(events, "retired", "denied")
            assert "result" not in retired
            assert runtime.capability_authority.restore_trusted()
            await dispatch(
                runtime,
                "control.capability.execute",
                "new-epoch",
                {**request, "sequence": 5},
                owner,
            )
            renewed = await wait_for_state(events, "new-epoch", "failed")
            assert "stale" in renewed["error"] and "result" not in renewed
        finally:
            await events.close()
            await runtime.close()

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["changed", "replaced", "renamed", "forged_range", "forged"])
def test_compare_rejects_stale_or_altered_observation(tmp_path, failure):
    async def run():
        first = tmp_path / "first.txt"
        first.write_text("original\n")
        (tmp_path / "second.txt").write_text("other\n")
        paths = AuthorizedPaths((AuthorizedRoot("workspace", tmp_path),))
        read = FilesReadTool(paths)
        left, right = await receipt(read, "first.txt"), await receipt(read, "second.txt")
        if failure == "changed":
            first.write_text("changed in place\n")
        if failure in {"replaced", "renamed"}:
            first.rename(tmp_path / "old.txt")
            if failure == "replaced":
                first.write_text("original\n")
            else:
                left["path"] = "old.txt"
        if failure == "forged_range":
            left["start_line"] += 1
        if failure == "forged":
            left["token"] = "0" * 64
        with pytest.raises(ToolError, match="stale"):
            await FilesCompareTool(paths, lambda _: TEST_SCOPE).execute(
                {"left": left, "right": right}, CancellationToken()
            )

    asyncio.run(run())


def test_compare_bounds_binary_output_and_cancelled_reads(tmp_path):
    async def run():
        (tmp_path / "binary").write_bytes(b"not\0text")
        (tmp_path / "first.txt").write_text("\t" * 3000, encoding="utf-8")
        (tmp_path / "second.txt").write_text("\f" * 3000, encoding="utf-8")
        paths = AuthorizedPaths((AuthorizedRoot("workspace", tmp_path),))
        read = FilesReadTool(paths)
        binary = await read.execute({"root": "workspace", "path": "binary"}, CancellationToken())
        assert "comparison_observation" not in binary.data
        left, right = await receipt(read, "first.txt"), await receipt(read, "second.txt")
        args = {"left": left, "right": right}
        compare = FilesCompareTool(paths, lambda _: TEST_SCOPE)
        ToolRegistry((compare,)).validate(compare, args)
        cancelled = CancellationToken()
        cancelled.cancel("fixture")
        with pytest.raises(OperationCancelled):
            await compare.execute(args, cancelled)
        result = await compare.execute(args, CancellationToken())
        assert result.truncated
        assert len(json.dumps(dict(result.data)).encode()) < 16_384
        assert result.data["left"]["lines"] <= 40

    asyncio.run(run())
