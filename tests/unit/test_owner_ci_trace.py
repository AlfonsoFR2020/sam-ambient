import json

import pytest

from scripts.owner_lifecycle_probe import Observer
from tests.fixtures.owner_ci_trace import OwnerCiTrace, observer_for_ci


def test_disabled_is_original_observer(monkeypatch):
    monkeypatch.delenv("SAM_CI_TRACE_DIR", raising=False)
    assert type(observer_for_ci()) is Observer


@pytest.mark.parametrize(
    "order", [("system.ready", "model.completed"), ("model.completed", "system.ready")]
)
def test_wire_reception_retained_independently_of_assertion_order(order):
    trace = OwnerCiTrace()
    for kind in order:
        trace.observe(
            json.dumps({"type": kind, "payload": {"text": "PRIVATE", "proof": "SECRET"}}),
            "received",
            1,
        )
    assert [r["type"] for r in trace.records] == list(order)
    assert "PRIVATE" not in json.dumps(list(trace.trace))
    assert "SECRET" not in json.dumps(list(trace.trace))


def test_bounds_and_connection_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("SAM_CI_TRACE_DIR", str(tmp_path))
    trace = observer_for_ci()
    trace.mark("send")
    for i in range(1000):
        trace.observe(
            json.dumps({"type": "control.user_message.submit", "command_id": str(i)}),
            "sent",
            i // 500,
        )
    assert len(trace.trace) == 128 and len(trace.records) == 512
    assert trace.trace[-1]["sequence"] == 1000 and trace.trace[-1]["epoch"] == 1
    trace.save()
    assert len(json.loads((tmp_path / "owner-ci-trace.json").read_text())) == 128


def test_rejected_frames_and_phase_validation():
    trace = OwnerCiTrace()
    for raw in (None, "broken", "x" * 262145, '{"type":"unrelated"}'):
        trace.observe(raw, "received", 1)
    assert not trace.trace
    trace.observe('{"type":"provider.discovery","payload":{"request_id":"scan-1"}}', "received", 2)
    assert trace.trace[-1]["request_id"] == "scan-1"
    with pytest.raises(ValueError):
        trace.mark("private arbitrary content")
