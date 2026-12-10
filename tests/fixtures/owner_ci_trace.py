"""Explicit test-only wire/phase diagnostics; never imported by application startup."""

import asyncio
import json
import os
from collections import deque
from pathlib import Path

from scripts.owner_lifecycle_probe import Observer


class OwnerCiTrace(Observer):
    def __init__(self):
        super().__init__()
        self.phase = "startup"
        self.sequence = 0
        self.trace = deque(maxlen=128)

    def mark(self, phase):
        if phase not in {
            "startup",
            "wire-ready",
            "conversation-click",
            "send",
            "completed",
            "failure",
        }:
            raise ValueError("unknown fixture phase")
        self.phase = phase

    def observe(self, raw, direction, epoch):
        before = self.records[-1] if self.records else None
        self.frame(raw, direction)
        if not self.records or self.records[-1] is before:
            return
        event = self.records[-1]
        self.sequence += 1
        # Never copy payload, text, proof, provider names, errors or DOM content.
        self.trace.append(
            {
                "sequence": self.sequence,
                "phase": self.phase,
                "epoch": epoch,
                "type": event["type"],
                "direction": direction,
                "elapsed_ms": event["elapsed_ms"],
                **{k: event[k] for k in ("session_id", "generation_id", "turn_id") if k in event},
                "request_id": event.get("command_id")
                or event.get("payload", {}).get("command_id")
                or event.get("payload", {}).get("request_id"),
            }
        )

    def attach(self, page):
        def opened(ws):
            self.connections += 1
            epoch = self.connections
            ws.on("framesent", lambda raw: self.observe(raw, "sent", epoch))
            ws.on("framereceived", lambda raw: self.observe(raw, "received", epoch))
            ws.on("close", lambda: setattr(self, "closed", self.closed + 1))

        page.on("websocket", opened)

    def save(self):
        target = os.environ.get("SAM_CI_TRACE_DIR")
        if target:
            path = Path(target)
            path.mkdir(parents=True, exist_ok=True)
            (path / "owner-ci-trace.json").write_text(
                json.dumps(list(self.trace), indent=2), encoding="utf-8"
            )

    async def snapshot(self, page, phase):
        """Optional synthetic-page diagnostics; output failure never masks cleanup."""
        target = os.environ.get("SAM_CI_TRACE_DIR")
        if not target or phase not in {"conversation-click", "completed", "failure"}:
            return
        path = Path(target)
        try:
            await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
            if page.is_closed():
                return
            facts = await page.get_by_role("button", name="Conversation", exact=True).evaluate_all(
                """nodes => nodes.slice(0, 4).map(node => {
                  const r = node.getBoundingClientRect();
                  const hit = document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                  return {disabled:node.disabled, visible:r.width>0 && r.height>0,
                    bounds:{x:r.x,y:r.y,width:r.width,height:r.height},
                    receivesPointer:hit===node || node.contains(hit)};
                })"""
            )
            await asyncio.to_thread(
                (path / f"{phase}.json").write_text,
                json.dumps({"phase": phase, "conversation": facts}, indent=2),
                encoding="utf-8",
            )
            await page.screenshot(path=str(path / f"{phase}.png"), timeout=1000)
        except Exception:
            # Instrumentation is not product behavior or a new success criterion.
            return


def observer_for_ci():
    return OwnerCiTrace() if os.environ.get("SAM_CI_TRACE_DIR") else Observer()
