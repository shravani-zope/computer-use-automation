from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

LocatorBy = Literal[
    "role",
    "label",
    "placeholder",
    "text",
    "captioned_table",
    "row_link",
    "labeled_value",
    "cell_pair",
]


class Locator(BaseModel):
    """How to find a control. Ordered from most to least portable.

    `role` + accessible name is the default: it survives CSS churn and is the
    same idea we would use on a desktop accessibility tree. CSS/XPath are
    deliberately absent from the primary path.
    """

    by: LocatorBy
    role: str | None = None
    name: str | None = None
    name_from_input: str | None = None
    exact: bool = False
    text: str | None = None
    nth: int | None = None
    frame: str | None = None
    caption: str | None = None
    row_header: str | None = None
    column: str | None = None
    cell_equals_input: str | None = None
    link_name: str | None = None


class Target(BaseModel):
    """A control identity: a stable logical id plus locators to resolve it."""

    control_id: str
    primary: Locator
    fallbacks: list[Locator] = Field(default_factory=list)


class ValueSource(BaseModel):
    kind: Literal["input", "literal", "output"]
    name: str | None = None
    value: str | None = None


class Checkpoint(BaseModel):
    kind: Literal[
        "url_pattern",
        "role_visible",
        "text_contains",
        "alert_contains",
        "outputs_present",
        "value_equals_input",
        "any_business_outcome",
    ]
    pattern: str | None = None
    role: str | None = None
    name: str | None = None
    text: str | None = None
    names: list[str] | None = None
    input_name: str | None = None
    timeout_ms: int = 8000


class ExtractBinding(BaseModel):
    output: str
    target: Target
    required: bool = True


class Signal(BaseModel):
    kind: Literal["alert_contains", "text_contains", "url_pattern"]
    text: str | None = None
    pattern: str | None = None


class BusinessOutcome(BaseModel):
    code: str
    when: str
    signals: list[Signal]


class FieldSpec(BaseModel):
    name: str
    type: Literal["string", "money", "integer", "url"] = "string"
    required: bool = True
    sensitive: bool = False
    description: str = ""
    default: str | None = None


class Contract(BaseModel):
    inputs: list[FieldSpec]
    outputs: list[FieldSpec] = Field(default_factory=list)
    business_outcomes: list[BusinessOutcome] = Field(default_factory=list)


class RecoveryRule(BaseModel):
    """Deterministic handling of known runtime interruptions."""

    id: str
    when: Signal
    op: Literal["click", "hard_failure"]
    target: Target | None = None
    failure_code: str | None = None
    max_times: int = 1


class Step(BaseModel):
    id: str
    op: Literal["fill", "click", "press", "extract", "dismiss", "wait", "human"]
    risk: Literal["safe", "risky", "irreversible"] = "safe"
    target: Target | None = None
    source: ValueSource | None = None
    key: str | None = None
    extracts: list[ExtractBinding] = Field(default_factory=list)
    checkpoint: Checkpoint | None = None
    wait_ms: int = 0
    note: str | None = None


class AppFamily(BaseModel):
    id: str
    vendor: str
    surface_kind: Literal["web", "desktop"] = "web"
    entry_path: str = "/"


class Provenance(BaseModel):
    recorded_at: str
    source_run_id: str
    model: str | None = None
    surface: str = "web_a11y"
    note: str = "Compiled from a discovery run. Raw model transcript is not stored."


class Artifact(BaseModel):
    """A versioned, reviewable, agent-invocable capability.

    This is the production contract. Replay never consults the model: it
    walks `steps`, resolves `Target`s, binds `contract.inputs`, and returns
    either outputs, a declared business outcome, or a structured failure.
    """

    schema_version: str = "1.0.0"
    id: str
    version: int = 1
    title: str
    description: str
    status: Literal["draft", "approved"] = "draft"
    app_family: AppFamily
    contract: Contract
    policy_ref: str = "policies/default.json"
    risk: Literal["read_only", "reversible", "irreversible"] = "read_only"
    steps: list[Step]
    success: Checkpoint
    recovery: list[RecoveryRule] = Field(default_factory=list)
    provenance: Provenance | None = None

    def input_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.contract.inputs}

    def output_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.contract.outputs}

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)

    @classmethod
    def from_path(cls, path: str | Any) -> Artifact:
        from pathlib import Path

        return cls.model_validate_json(Path(path).read_text(encoding="utf-8"))
