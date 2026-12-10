import asyncio
import io
import json
import sys

import pytest

from sam_ambient.core.owner import OwnerAuthorityError, OwnerSession, read_owner_bootstrap
from sam_ambient.supervisor.owner_window import OwnerWindow


def test_mutual_connection_proof_rotation_and_secret_redaction(caplog):
    owner = OwnerSession()
    first = owner.challenge("core-1")
    second = owner.challenge("core-1")
    proof = owner.proof(first)
    assert owner.verify(first, proof)
    assert not owner.verify(second, proof)
    assert not owner.verify(first, None)
    assert not owner.verify(first, "0" * 64)
    other = OwnerSession()
    assert not other.verify(first, proof)
    with pytest.raises(OwnerAuthorityError, match="Untrusted core"):
        other.proof(first)
    secret = owner.bootstrap_line()[10:-1].decode()
    assert secret not in repr(owner)
    assert secret not in json.dumps(first)
    assert secret not in caplog.text
    owner.revoke()
    owner.revoke()
    assert not owner.verify(first, proof)
    with pytest.raises(OwnerAuthorityError, match="revoked"):
        owner.proof(second)


def test_private_bootstrap_consumes_only_first_record(monkeypatch):
    owner = OwnerSession()
    source = io.TextIOWrapper(io.BytesIO(owner.bootstrap_line() + b"SAM_STOP quit\n"))
    monkeypatch.setattr(sys, "stdin", source)
    child = read_owner_bootstrap()
    challenge = child.challenge("core-1")
    assert child.verify(challenge, owner.proof(challenge))
    assert source.readline() == "SAM_STOP quit\n"


@pytest.mark.parametrize("value", [b"", b"SAM_OWNER nope\n", b"SAM_STOP quit\n", b"x" * 200])
def test_bootstrap_rejects_invalid_records_without_echoing(value, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(value)))
    with pytest.raises(OwnerAuthorityError, match="bootstrap unavailable"):
        read_owner_bootstrap()


@pytest.mark.parametrize("value", [{}, {"type": "control.application.quit"}, {"proof": "secret"}])
def test_signer_rejects_non_challenge_data(value):
    with pytest.raises(OwnerAuthorityError, match="Invalid owner"):
        OwnerSession().proof(value)


@pytest.mark.parametrize(
    "url",
    [
        "http://evil.test/",
        "http://127.0.0.1:8766.evil.test/",
        "http://x:y@127.0.0.1:8766/",
        "file:///tmp/ui.html",
        "http://127.0.0.1:1420/",
    ],
)
def test_owner_bootstrap_is_not_available_to_other_origins(url):
    assert not OwnerWindow._trusted_url(url, "http://127.0.0.1:8766")


def test_owner_assets_are_shipped_files_not_arbitrary_local_paths(tmp_path):
    assets = tmp_path / "static"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("trusted", encoding="utf-8")
    script = assets / "assets" / "app.js"
    script.write_text("trusted", encoding="utf-8")
    window = OwnerWindow(tmp_path, OwnerSession(), asset_root=assets)
    origin = "http://127.0.0.1:8766"
    assert window._asset_path(origin + "/?shell=app", origin) == assets / "index.html"
    assert window._asset_path(origin + "/assets/app.js", origin) == script
    for value in [
        "/secret.txt",
        "/assets/../../secret",
        "/assets/%2e%2e/%2e%2e/secret",
        "/assets/%00",
    ]:
        assert window._asset_path(origin + value, origin) is None
    assert window._asset_path("https://evil.test/assets/app.js", origin) is None


@pytest.mark.parametrize("observed_close", [False, True])
@pytest.mark.parametrize("target_closed", [False, True])
def test_owner_window_only_suppresses_known_closed_target(tmp_path, observed_close, target_closed):
    errors = pytest.importorskip("playwright._impl._errors")
    error = (
        errors.TargetClosedError("Target closed")
        if target_closed
        else RuntimeError("cleanup failed")
    )
    stopped = []

    class Context:
        async def close(self):
            raise error

    class Driver:
        async def stop(self):
            stopped.append(True)

    async def scenario():
        window = OwnerWindow(tmp_path, OwnerSession())
        window._context = Context()
        window._driver = Driver()
        if observed_close:
            window._closed.set()
        if observed_close and target_closed:
            await window.aclose()
        else:
            with pytest.raises(type(error)) as caught:
                await window.aclose()
            assert caught.value is error
        assert stopped == [True]
        await window.aclose()
        assert stopped == [True]
        assert await window.wait_closed()

    asyncio.run(scenario())


@pytest.mark.parametrize("exit_code", [0, 2147483651])
def test_owner_window_reads_browser_exit_after_close(tmp_path, exit_code):
    async def scenario():
        window = OwnerWindow(tmp_path, OwnerSession())
        window._browser_log = tmp_path / "browser.log"
        window._closed.set()
        window._browser_log.write_text(
            f"pw:browser [pid=42] <process did exit: exitCode={exit_code}, signal=null> +4s\n",
            encoding="utf-8",
        )
        assert await window.wait_closed()
        assert window.failure_code == (exit_code or None)

    asyncio.run(scenario())
