"""Shared error type. Stage + detail map onto status events (brief §9) and errors.yaml."""

from __future__ import annotations


class RenderError(Exception):
    """A render step failed. `stage` says where, `detail` is a message or FFmpeg stderr tail."""

    def __init__(self, stage: str, detail: str):
        self.stage = stage
        self.detail = detail
        super().__init__(f"[{stage}] {detail}")

    def as_event(self) -> dict[str, str]:
        """Fields for a status event (Phase 6 fills run/group/timestamps)."""
        return {"stage": f"render_{self.stage}", "status": "failed", "error": self.detail}


def stderr_tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])
