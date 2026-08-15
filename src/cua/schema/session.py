from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ControlState(BaseModel):
    """Who may act on the live session.

    generation increments on every transfer so a stale resume cannot clobber
    a newer decision.
    """

    owner: Literal["agent", "human", "paused"] = "agent"
    generation: int = 0
    command: Literal["resume", "abort"] | None = None
    note: str | None = None
    updated_at: str = ""


class InterventionRequest(BaseModel):
    session_id: str
    run_id: str
    reason: str
    step_id: str | None = None
    goal: str | None = None
    capability_id: str | None = None
    url: str | None = None
    screenshot_path: str | None = None
    observation_excerpt: str = ""
    created_at: str = ""


class SessionMeta(BaseModel):
    session_id: str
    run_id: str
    target_url: str
    headed: bool = False
    cdp_port: int | None = None
    cdp_ws: str | None = None
    user_data_dir: str | None = None
    created_at: str = ""
    extra: dict[str, str] = Field(default_factory=dict)
