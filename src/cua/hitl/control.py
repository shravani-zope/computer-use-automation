from __future__ import annotations

import time

from cua.evidence.logger import utcnow
from cua.schema.runtime import Observation
from cua.schema.session import ControlState, InterventionRequest
from cua.session.store import SessionStore


class ControlPlane:
    """Pause automation, cede the live session, resume on the same browser.

    The headed Playwright window IS the operator surface. This plane is the
    seam: who is allowed to act, and how control moves. A richer console
    would sit on the same files (control.json / intervention.json) and the
    same CDP endpoint.
    """

    def __init__(self, store: SessionStore, session_id: str) -> None:
        self.store = store
        self.session_id = session_id

    def yield_to_human(
        self,
        *,
        run_id: str,
        reason: str,
        observation: Observation,
        step_id: str | None = None,
        goal: str | None = None,
        capability_id: str | None = None,
        screenshot_path: str | None = None,
    ) -> InterventionRequest:
        req = InterventionRequest(
            session_id=self.session_id,
            run_id=run_id,
            reason=reason,
            step_id=step_id,
            goal=goal,
            capability_id=capability_id,
            url=observation.url,
            screenshot_path=screenshot_path,
            observation_excerpt=observation.summary_for_model(1200),
            created_at=utcnow(),
        )
        self.store.write_intervention(req)
        current = self.store.read_control(self.session_id)
        self.store.write_control(
            self.session_id,
            ControlState(
                owner="human",
                generation=current.generation + 1,
                command=None,
                note=reason,
            ),
        )
        return req

    def wait_for_return(self, timeout_s: float = 600.0, poll_s: float = 0.4) -> ControlState:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            control = self.store.read_control(self.session_id)
            if control.owner == "agent" and control.command in {"resume", "abort"}:
                return control
            time.sleep(poll_s)
        raise TimeoutError("human did not return control before timeout")

    def take_control(self, note: str | None = None) -> None:
        current = self.store.read_control(self.session_id)
        self.store.write_control(
            self.session_id,
            ControlState(
                owner="human",
                generation=current.generation + 1,
                command=None,
                note=note or current.note,
            ),
        )

    def resume(self, note: str) -> None:
        current = self.store.read_control(self.session_id)
        self.store.write_control(
            self.session_id,
            ControlState(
                owner="agent",
                generation=current.generation + 1,
                command="resume",
                note=note,
            ),
        )

    def abort(self, note: str) -> None:
        current = self.store.read_control(self.session_id)
        self.store.write_control(
            self.session_id,
            ControlState(
                owner="agent",
                generation=current.generation + 1,
                command="abort",
                note=note,
            ),
        )
