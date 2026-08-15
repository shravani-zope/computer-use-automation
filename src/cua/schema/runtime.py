from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class CatalogEntry(BaseModel):
    """Ephemeral per-observation handle. Never stored in an artifact."""

    ref: str
    role: str
    name: str
    frame: str | None = None
    nth: int = 0
    value: str | None = None
    clickable: bool = False
    editable: bool = False


class Observation(BaseModel):
    url: str
    title: str
    frame_names: list[str] = Field(default_factory=list)
    catalog: list[CatalogEntry] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)
    text_excerpt: str = ""
    screenshot_path: str | None = None

    def by_ref(self, ref: str) -> CatalogEntry | None:
        for e in self.catalog:
            if e.ref == ref:
                return e
        return None

    def summary_for_model(self, max_chars: int = 6000) -> str:
        lines = [
            f"url: {self.url}",
            f"title: {self.title}",
            f"frames: {', '.join(self.frame_names) or '(none)'}",
        ]
        if self.alerts:
            lines.append("alerts:")
            lines.extend(f"  - {a}" for a in self.alerts)
        lines.append("controls:")
        for e in self.catalog:
            flags = []
            if e.editable:
                flags.append("editable")
            if e.clickable:
                flags.append("clickable")
            flag = f" [{', '.join(flags)}]" if flags else ""
            val = f" value={e.value!r}" if e.value else ""
            frame = f" frame={e.frame}" if e.frame else ""
            lines.append(f"  {e.ref}: {e.role} {e.name!r}{frame}{val}{flag}")
        blob = "\n".join(lines)
        if len(blob) > max_chars:
            return blob[: max_chars - 20] + "\n...[truncated]"
        return blob


class AgentDecision(BaseModel):
    thought: str = Field(description="Short rationale. No secrets, no raw PII values.")
    action: Literal["click", "fill", "press", "extract", "dismiss", "wait", "done", "escalate"]
    ref: str | None = None
    value: str | None = None
    value_from_input: str | None = None
    key: str | None = None
    extracts: list[dict[str, str]] = Field(
        default_factory=list,
        description="[{output, ref}] bindings to read from the current catalog",
    )
    done_outputs: dict[str, str] = Field(default_factory=dict)
    business_outcome: str | None = None
    escalate_reason: str | None = None
    control_id: str | None = Field(
        default=None,
        description="Stable logical name for the control, e.g. member_search_input",
    )


class ActResult(BaseModel):
    ok: bool
    error: str | None = None
    extracted: dict[str, str] = Field(default_factory=dict)


class RunResult(BaseModel):
    run_id: str
    kind: Literal["success", "business_outcome", "hard_failure", "escalated", "cancelled"]
    capability_id: str | None = None
    step_id: str | None = None
    business_outcome: str | None = None
    outputs: dict[str, str] = Field(default_factory=dict)
    error_code: str | None = None
    expected: str | None = None
    observed: str | None = None
    message: str = ""
    evidence_dir: str | None = None

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)
