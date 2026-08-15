"""Per-tenant locator overlays for the same app family / capability."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from cua.schema.artifact import Artifact, Locator


class Overlay(BaseModel):
    tenant: str
    app_family: str
    locators: dict[str, Locator] = Field(default_factory=dict)
    notes: str = ""


def load_overlay(path: str | Path) -> Overlay:
    return Overlay.model_validate_json(Path(path).read_text(encoding="utf-8"))


def apply_overlay(artifact: Artifact, overlay: Overlay | None) -> Artifact:
    if overlay is None:
        return artifact
    clone = artifact.model_copy(deep=True)
    for step in clone.steps:
        if step.target and step.target.control_id in overlay.locators:
            step.target.primary = overlay.locators[step.target.control_id]
        for binding in step.extracts:
            if binding.target.control_id in overlay.locators:
                binding.target.primary = overlay.locators[binding.target.control_id]
    return clone


def overlay_for_tenant(tenant: str | None, overlays_dir: Path | None = None) -> Overlay | None:
    if not tenant or tenant == "lakeside":
        return None
    root = overlays_dir or Path("tenants") / tenant
    path = root / "overlay.json"
    if path.exists():
        return load_overlay(path)
    return None
