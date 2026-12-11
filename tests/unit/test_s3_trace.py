import json

from tests.fixtures.owner_ci_trace import OwnerCiTrace


def test_real_component_error_terminal_is_observable_without_private_payload():
    trace = OwnerCiTrace()
    trace.observe(
        json.dumps(
            {
                "type": "component.error",
                "session_id": "synthetic-session",
                "generation_id": "synthetic-generation",
                "payload": {
                    "component": "history",
                    "error": "PRIVATE_ERROR_SENTINEL",
                    "text": "PRIVATE_TEXT",
                    "outcome": "failed",
                    "command_id": "synthetic-request",
                },
            }
        ),
        "received",
        1,
    )
    assert len(trace.trace) == 1
    assert trace.trace[0]["type"] == "component.error"
    assert trace.records[0]["payload"] == {"outcome": "failed", "command_id": "synthetic-request"}
    assert trace.trace[0]["request_id"] == "synthetic-request"
    assert "PRIVATE_" not in repr(trace.trace)
