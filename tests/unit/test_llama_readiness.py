import subprocess

import pytest

from scripts.llama_readiness import (
    Milestone,
    Policy,
    Reply,
    Retirement,
    log_milestone,
    observe_retirement,
    retire_owned,
    wait_for_llama,
)


def test_retirement_followup_requires_both_process_exit_and_closed_endpoint():
    fake = Clock()
    observed = observe_retirement(
        poll=lambda: 0 if fake() >= 0.2 else None,
        endpoint_listening=lambda: False if fake() >= 0.3 else True,
        window_s=0.5,
        clock=fake,
        sleep=fake.advance,
    )
    assert observed.complete and observed.exit_code == 0
    assert observed.elapsed_s == pytest.approx(0.3)
    unknown = observe_retirement(
        poll=lambda: 0,
        endpoint_listening=lambda: None,
        window_s=0.2,
        clock=fake,
        sleep=fake.advance,
    )
    assert not unknown.complete and unknown.endpoint_listening is None


class Clock:
    now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def wait(clock, get, progress=lambda: Milestone.NONE, poll=lambda: None, **kwargs):
    return wait_for_llama(
        "gemma",
        poll=poll,
        get=get,
        milestone=progress,
        clock=clock,
        sleep=clock.advance,
        policy=Policy(initial_s=4, progress_s=3, hard_s=10, poll_s=0.5, request_s=0.6),
        **kwargs,
    )


def test_delayed_startup_extends_only_for_new_progress_and_waits_for_exact_alias():
    clock = Clock()

    def progress():
        return (
            Milestone.SLOTS_INITIALIZED
            if clock() >= 5
            else Milestone.MODEL_LOADING
            if clock() >= 3
            else Milestone.NONE
        )

    def get(path, _budget):
        if path == "/health":
            return Reply(200, {"status": "ok"}) if clock() >= 6 else Reply(503)
        return Reply(200, {"data": [{"id": "gemma"}] if clock() >= 7 else []})

    result = wait(clock, get, progress)
    assert result.outcome == "ready"
    assert result.timeline[-1] == ("model_ready", 7.0)


def test_wrong_health_endpoint_and_wrong_payload_are_distinct():
    clock = Clock()
    result = wait(clock, lambda path, _budget: Reply(404) if path == "/health" else None)
    assert result.outcome == "health_probe_rejected"
    assert result.provider_status == 404
    assert wait(clock, lambda *_: Reply(200, {"data": []})).outcome == "unexpected_health_payload"


def test_repeat_loading_marker_cannot_hide_a_stall():
    clock = Clock()
    outcome = wait(clock, lambda *_: None, lambda: Milestone.MODEL_LOADING)
    assert outcome.outcome == "loading_progress_expired"
    assert clock() == 4.0


def test_budget_is_not_a_poll_count_and_late_success_cannot_clear_deadline():
    clock = Clock()
    requests = []

    def get(path, budget):
        requests.append((path, budget))
        clock.advance(budget)
        return Reply(200, {"status": "ok"}) if clock() >= 4 else None

    assert wait(clock, get).outcome == "listener_unconfirmed"
    assert clock() == 4.0
    assert len(requests) < 8


def test_distinguishes_missing_alias_from_a_loading_process_and_rechecks_exit():
    clock = Clock()

    def get(path, _budget):
        return Reply(200, {"status": "ok"} if path == "/health" else {"data": [{"id": "other"}]})

    mismatch = wait(clock, get)
    assert mismatch.outcome == "alias_mismatch"
    assert mismatch.health_status == 200 and mismatch.inventory_status == 200
    assert wait(clock, get, poll=lambda: 7).exit_code == 7


def test_progress_cannot_move_the_hard_deadline():
    clock = Clock()

    def progress():
        return (
            Milestone.LISTENING_LOGGED
            if clock() >= 8
            else Milestone.MODEL_LOADED
            if clock() >= 6
            else Milestone.SLOTS_INITIALIZED
            if clock() >= 4
            else Milestone.MODEL_LOADING
            if clock() >= 2
            else Milestone.NONE
        )

    assert wait(clock, lambda *_: Reply(503), progress).outcome == "model_loaded_health_unconfirmed"
    assert clock() == 10.0


def test_persistent_503_reaches_http_without_proving_initialization():
    clock = Clock()
    outcome = wait(clock, lambda *_: Reply(503))
    assert outcome.outcome == "http_service_unavailable"
    assert outcome.health_status == 503 and outcome.inventory_status is None
    assert outcome.elapsed_s == 4.0
    assert outcome.last_phase == "http" and outcome.first_unavailable_s == 0.0
    assert [stage for stage, _ in outcome.timeline] == ["process_alive", "http_bound"]
    assert clock() == 4.0


@pytest.mark.parametrize("cancel", [True, False])
def test_cancellation_or_exit_during_inventory_wins_over_success(cancel):
    clock = Clock()
    inventory_seen = False

    def get(path, _budget):
        nonlocal inventory_seen
        if path == "/health":
            return Reply(200, {"status": "ok"})
        inventory_seen = True
        return Reply(200, {"data": [{"id": "gemma"}]})

    outcome = wait(
        clock,
        get,
        poll=lambda: 7 if inventory_seen and not cancel else None,
        cancelled=lambda: inventory_seen and cancel,
    )
    assert outcome.outcome == ("cancelled" if cancel else "process_exited")
    assert "model_ready" not in dict(outcome.timeline)


def test_retirement_does_not_touch_a_server_the_caller_does_not_own():
    def forbidden(*_args, **_kwargs):
        raise AssertionError("externally owned process must be left alone")

    assert (
        retire_owned(poll=forbidden, terminate=forbidden, wait=forbidden, owned=False)
        == Retirement.NOT_OWNED
    )


def test_log_accepts_new_milestones_but_ignores_tokenizer_warnings(tmp_path):
    path = tmp_path / "owned.log"
    path.write_text("load_model: loading model\nwarning: tokenizer\n", encoding="utf-8")
    assert log_milestone(path) == Milestone.MODEL_LOADING
    path.write_text("server_run_i: model loaded\nserver_on_li: listening on\n", encoding="utf-8")
    assert log_milestone(path) == Milestone.LISTENING_LOGGED


def test_cleanup_leaves_still_running_process_to_enclosing_job():
    calls = []

    def wait_timeout(*, timeout):
        calls.append(timeout)
        raise subprocess.TimeoutExpired("owned llama", timeout)

    status = retire_owned(
        poll=lambda: None, terminate=lambda: calls.append("terminate"), wait=wait_timeout
    )
    assert status == Retirement.CONTAINMENT_REQUIRED
    assert calls == ["terminate", 6.0]
