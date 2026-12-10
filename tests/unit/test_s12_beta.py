"""Offline regressions for the S12 beta launch contract."""

from sam_ambient.adapters.ui.websocket import DEFAULT_ALLOWED_ORIGINS
from sam_ambient.core.owner import OwnerSession
from sam_ambient.runtime import RuntimeConfig, SamRuntime
from sam_ambient.supervisor.browser import BrowserHandoff
from sam_ambient.supervisor.cli import _trusted_core_command, build_parser
from tests.unit.test_cli import FakeProvider


def test_beta_launch_routes_both_explicit_ports(tmp_path):
    args = build_parser().parse_args(["--port", "18765", "--ui-port", "18766"])
    argv = _trusted_core_command(args, tmp_path)
    assert argv[argv.index("--owner-ui-port") + 1] == "18766"
    browser = BrowserHandoff(
        args.ui_port,
        core_port=args.port,
        mode="app",
        root=tmp_path,
        owner_session=OwnerSession(),
    )
    assert browser.window.core_url == "ws://127.0.0.1:18765"
    assert "http://127.0.0.1:18766" not in DEFAULT_ALLOWED_ORIGINS


def test_beta_origin_is_exact_and_requires_an_owner(tmp_path):
    import asyncio

    async def check():
        config = RuntimeConfig(tmp_path, owner_ui_port=18766)
        for owner in (None, OwnerSession()):
            runtime = SamRuntime(FakeProvider(), config, owner_session=owner)
            try:
                expected = DEFAULT_ALLOWED_ORIGINS + (("http://127.0.0.1:18766",) if owner else ())
                assert runtime.bridge.allowed_origins == expected
            finally:
                await runtime.close()

    asyncio.run(check())
