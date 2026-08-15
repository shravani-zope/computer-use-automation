from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cua.safety.policy import redact_text


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EvidenceLog:
    """Append-only JSONL of what happened and why. Sensitive values redacted."""

    def __init__(self, directory: Path, extra_redact: list[str] | None = None) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "events.jsonl"
        self.extra_redact = extra_redact or []

    def emit(self, event: str, **fields: Any) -> None:
        record = {"ts": utcnow(), "event": event, **fields}
        line = redact_text(json.dumps(record, default=str), extra=self.extra_redact)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def new_run_dir(kind: str, run_id: str, root: Path | None = None) -> Path:
    root = root or Path(os.environ.get("CUA_EVIDENCE_DIR", "evidence/runs"))
    path = root / f"{kind}-{run_id}"
    path.mkdir(parents=True, exist_ok=True)
    return path
