"""Pack owner-selected observed excerpts within the existing attachment budget."""

import json
from collections.abc import Sequence

MAX_WORKSPACE_OBSERVATION_BYTES = 4096
MAX_WORKSPACE_SYNTHESIS_RESULTS = 3
WORKSPACE_SYNTHESIS_EXCERPT_CHARS = 320
_TRUST = "untrusted_observed_workspace_data"


def workspace_synthesis(contexts: Sequence[str]) -> str:
    if not 2 <= len(contexts) <= MAX_WORKSPACE_SYNTHESIS_RESULTS:
        raise ValueError("Select two or three different workspace results")
    results = []
    for context in contexts:
        if len(context.encode("utf-8")) > MAX_WORKSPACE_OBSERVATION_BYTES:
            raise ValueError("Workspace observation exceeds the attachment budget")
        source = json.loads(context)
        if not isinstance(source, dict) or source.get("type") != "sam.workspace.observation":
            raise ValueError("Invalid workspace observation")
        path, line, excerpt, truncated = (
            source.get(key) for key in ("path", "start_line", "excerpt", "truncated")
        )
        if (
            source.get("trust") != _TRUST
            or not isinstance(path, str)
            or not 0 < len(path) <= 320
            or type(line) is not int
            or line < 1
            or not isinstance(excerpt, str)
            or not isinstance(truncated, bool)
        ):
            raise ValueError("Invalid workspace observation")
        prefix = excerpt[:WORKSPACE_SYNTHESIS_EXCERPT_CHARS]
        results.append(
            {
                "path": path,
                "start_line": line,
                "excerpt": prefix,
                "truncated": truncated or prefix != excerpt,
            }
        )
    bounded = json.dumps(
        {"type": "sam.workspace.observations", "trust": _TRUST, "observations": results},
        ensure_ascii=False,
    )
    if len(bounded.encode("utf-8")) > MAX_WORKSPACE_OBSERVATION_BYTES:
        raise ValueError(
            "Selected workspace results exceed the attachment budget. Remove a result."
        )
    return bounded
