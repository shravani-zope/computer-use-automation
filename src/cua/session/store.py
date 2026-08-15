from __future__ import annotations

import json
from pathlib import Path

from cua.evidence.logger import utcnow
from cua.schema.session import ControlState, InterventionRequest, SessionMeta

ROOT = Path("sessions")


class SessionStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or ROOT
        self.root.mkdir(parents=True, exist_ok=True)

    def dir(self, session_id: str) -> Path:
        path = self.root / session_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_meta(self, meta: SessionMeta) -> None:
        (self.dir(meta.session_id) / "meta.json").write_text(meta.model_dump_json(indent=2), encoding="utf-8")

    def read_meta(self, session_id: str) -> SessionMeta:
        return SessionMeta.model_validate_json((self.dir(session_id) / "meta.json").read_text(encoding="utf-8"))

    def write_control(self, session_id: str, control: ControlState) -> None:
        control.updated_at = utcnow()
        (self.dir(session_id) / "control.json").write_text(control.model_dump_json(indent=2), encoding="utf-8")

    def read_control(self, session_id: str) -> ControlState:
        path = self.dir(session_id) / "control.json"
        if not path.exists():
            return ControlState(owner="agent", updated_at=utcnow())
        return ControlState.model_validate_json(path.read_text(encoding="utf-8"))

    def write_intervention(self, req: InterventionRequest) -> None:
        (self.dir(req.session_id) / "intervention.json").write_text(req.model_dump_json(indent=2), encoding="utf-8")

    def read_intervention(self, session_id: str) -> InterventionRequest | None:
        path = self.dir(session_id) / "intervention.json"
        if not path.exists():
            return None
        return InterventionRequest.model_validate_json(path.read_text(encoding="utf-8"))

    def list_paused(self) -> list[str]:
        ids: list[str] = []
        if not self.root.exists():
            return ids
        for child in self.root.iterdir():
            if not child.is_dir():
                continue
            ctrl_path = child / "control.json"
            if not ctrl_path.exists():
                continue
            data = json.loads(ctrl_path.read_text(encoding="utf-8"))
            if data.get("owner") in {"human", "paused"}:
                ids.append(child.name)
        return ids
