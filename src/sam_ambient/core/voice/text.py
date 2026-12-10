"""Project formatted replies to plain speech while keeping the saved reply intact."""

from __future__ import annotations

import re

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_REFERENCE = re.compile(r"^ {0,3}\[([^\]\n]+)\]:\s*(?:<?(?:https?://|mailto:)|[./])", re.I)
_LINK = re.compile(r"!?\[([^\]\n]*)\]\((?:[^()\n]|\([^()\n]*\))*\)")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)\1(?!`)")
_URL = re.compile(r"<(?:https?://|mailto:)[^<>\s]+>|\b(?:https?://|www\.)[^<>\s`]+", re.I)
_PREFIX = re.compile(r"^\s*(?:#{1,6}[ \t]+|>[ \t]*|[-+*][ \t]+|\d+[.)][ \t]+)")
_RULE = re.compile(r"^\s*(?:([-*_])\s*(?:\1\s*){2,})$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_EMPHASIS = tuple(
    re.compile(rf"(?<!\w){re.escape(marker)}(\S(?:.*?\S)?){re.escape(marker)}(?!\w)")
    for marker in ("***", "___", "**", "__", "~~", "*", "_")
)


def _prose_lines(text: str) -> list[str]:
    visible = []
    fence = ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if fence:
            if (
                marker
                and marker[1][0] == fence[0]
                and len(marker[1]) >= len(fence)
                and not marker[2].strip()
            ):
                fence = ""
            continue
        if marker and (marker[1][0] == "~" or "`" not in marker[2]):
            fence = marker[1]
            continue
        visible.append(line)
    return visible


def _inline(text: str, references: set[str]) -> str:
    # Protect code contents from Markdown emphasis handling, including operators.
    code_spans: list[str] = []

    def save_code(match: re.Match[str]) -> str:
        code_spans.append(match[2].strip())
        return f"\x00{len(code_spans) - 1}\x00"

    text = _CODE.sub(save_code, text.replace("\x00", ""))
    text = _LINK.sub(r"\1", text)
    text = re.sub(
        r"!?\[([^\]\n]+)\]\[([^\]\n]*)\]",
        lambda match: match[1] if (match[2] or match[1]).casefold() in references else match[0],
        text,
    )
    text = _URL.sub(lambda match: match[0][len(match[0].rstrip(".,;:!?")) :], text)
    for marker in _EMPHASIS:
        text = marker.sub(r"\1", text)
    return re.sub(r"\x00(\d+)\x00", lambda match: code_spans[int(match[1])], text)


def speech_text(text: str) -> str:
    """Read prose, link labels, inline code and table cells. Skip standalone code and URLs."""
    lines = _prose_lines(text)
    references = {match[1].casefold() for line in lines if (match := _REFERENCE.match(line))}
    spoken = []
    table = False
    for index, line in enumerate(lines):
        if _REFERENCE.match(line) or _RULE.fullmatch(line):
            continue
        if _TABLE_SEPARATOR.fullmatch(line):
            continue
        table = "|" in line and (
            table or (index + 1 < len(lines) and _TABLE_SEPARATOR.fullmatch(lines[index + 1]))
        )
        if table:
            cells = line.strip().strip("|").split("|")
            line = ", ".join(cell.strip() for cell in cells if cell.strip())
            line = line.rstrip(".") + "." if line else ""
        spoken.append(_inline(_PREFIX.sub("", line), references))
    return re.sub(r"\s+([,.;:!?])", r"\1", " ".join(" ".join(spoken).split()))
