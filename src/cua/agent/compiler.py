"""Compile a discovery transcript into a reviewable capability artifact.

The model transcript is not the artifact. We keep: ordered ops, durable
locators derived from the a11y catalog, parameterized inputs, typed
extracts, checkpoints, and known business-outcome signals.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from cua.evidence.logger import utcnow
from cua.schema.artifact import (
    AppFamily,
    Artifact,
    BusinessOutcome,
    Checkpoint,
    Contract,
    ExtractBinding,
    FieldSpec,
    Locator,
    Provenance,
    RecoveryRule,
    Signal,
    Step,
    Target,
    ValueSource,
)
from cua.schema.runtime import ActResult, AgentDecision, CatalogEntry, Observation


@dataclass
class Turn:
    observation: Observation
    decision: AgentDecision
    result: ActResult
    human_note: str | None = None


@dataclass
class Transcript:
    run_id: str
    goal: str
    target_url: str
    inputs: dict[str, str]
    outputs_wanted: list[str]
    model: str | None
    turns: list[Turn] = field(default_factory=list)
    final_outputs: dict[str, str] = field(default_factory=dict)
    business_outcome: str | None = None


def _entry_locator(entry: CatalogEntry) -> Locator:
    by = "role"
    if entry.role == "row":
        # Rows are recorded as role+name for the model; replay uses row_link.
        return Locator(by="role", role="link", name=entry.name.split("|")[-1].strip(), frame=entry.frame)
    return Locator(
        by="role",
        role=entry.role,
        name=entry.name,
        exact=True,
        frame=entry.frame,
        nth=entry.nth if entry.nth else None,
    )


def _control_id(decision: AgentDecision, entry: CatalogEntry | None, fallback: str) -> str:
    if decision.control_id:
        return decision.control_id
    if entry and entry.role == "textbox":
        return "member_search_input"
    if entry and entry.role == "button":
        return "search_button"
    if entry and entry.role == "link":
        return "open_member_link"
    return fallback


def compile_artifact(transcript: Transcript, capability_id: str | None = None) -> Artifact:
    steps: list[Step] = []
    n = 0
    for turn in transcript.turns:
        decision = turn.decision
        if decision.action in {"done", "wait"}:
            continue
        if turn.human_note:
            n += 1
            steps.append(
                Step(
                    id=f"s{n}",
                    op="human",
                    note=turn.human_note,
                    risk="safe",
                )
            )
            continue
        if decision.action == "escalate":
            continue
        entry = turn.observation.by_ref(decision.ref) if decision.ref else None
        n += 1
        sid = f"s{n}"
        cid = _control_id(decision, entry, f"ctrl_{n}")

        if decision.action == "extract":
            extracts = []
            for item in decision.extracts:
                node = turn.observation.by_ref(item.get("ref", ""))
                if not node:
                    continue
                extracts.append(
                    ExtractBinding(
                        output=item["output"],
                        target=Target(control_id=item["output"], primary=_entry_locator(node)),
                    )
                )
            steps.append(Step(id=sid, op="extract", extracts=extracts, risk="safe"))
            continue

        if entry is None:
            continue

        target = Target(control_id=cid, primary=_entry_locator(entry), fallbacks=_fallbacks(entry, cid, transcript.inputs))
        if decision.action == "fill":
            source = ValueSource(kind="literal", value=decision.value)
            if decision.value_from_input:
                source = ValueSource(kind="input", name=decision.value_from_input)
            else:
                for k, v in transcript.inputs.items():
                    if decision.value and decision.value == v:
                        source = ValueSource(kind="input", name=k)
                        break
            steps.append(
                Step(
                    id=sid,
                    op="fill",
                    target=target,
                    source=source,
                    checkpoint=Checkpoint(kind="value_equals_input", input_name=source.name) if source.kind == "input" else None,
                )
            )
        elif decision.action in {"click", "dismiss"}:
            steps.append(
                Step(
                    id=sid,
                    op="click" if decision.action == "click" else "dismiss",
                    target=target,
                    checkpoint=Checkpoint(kind="any_business_outcome", timeout_ms=5000),
                )
            )
        elif decision.action == "press":
            steps.append(Step(id=sid, op="press", target=target, key=decision.key or "Enter"))

    # Always end with a structured extract so replay does not depend on the model
    # having parsed table text during discovery.
    if "savings_balance" in transcript.outputs_wanted or "savings_balance" in transcript.final_outputs:
        n += 1
        steps.append(
            Step(
                id=f"s{n}",
                op="extract",
                extracts=[
                    ExtractBinding(
                        output="member_name",
                        required=False,
                        target=Target(
                            control_id="member_name",
                            primary=Locator(by="labeled_value", text="Name:"),
                            fallbacks=[Locator(by="role", role="heading", name=None)],
                        ),
                    ),
                    ExtractBinding(
                        output="savings_account_id",
                        required=False,
                        target=Target(
                            control_id="savings_account_id",
                            primary=Locator(by="cell_pair", caption="Accounts", row_header="Savings", column="Account"),
                        ),
                    ),
                    ExtractBinding(
                        output="savings_balance",
                        required=True,
                        target=Target(
                            control_id="savings_balance",
                            primary=Locator(by="cell_pair", caption="Accounts", row_header="Savings", column="Balance"),
                        ),
                    ),
                ],
                checkpoint=Checkpoint(kind="outputs_present", names=["savings_balance"]),
            )
        )

    outputs = [
        FieldSpec(name="member_name", type="string", required=False, sensitive=True, description="Member display name"),
        FieldSpec(name="savings_account_id", type="string", required=False, sensitive=True, description="Primary savings account id"),
        FieldSpec(name="savings_balance", type="money", required=True, sensitive=True, description="Primary savings balance as displayed"),
    ]
    inputs = [
        FieldSpec(name="member_id", type="string", description="Member number as shown on the core"),
        FieldSpec(
            name="base_url",
            type="url",
            required=False,
            default="http://127.0.0.1:8765",
            description="Tenant origin. Overlay per institution; never baked into locators.",
        ),
        FieldSpec(
            name="tenant",
            type="string",
            required=False,
            default="lakeside",
            description="Institution overlay id (same app family, different labels).",
        ),
    ]

    cap_id = capability_id or "lookup_member_savings_balance"
    return Artifact(
        id=cap_id,
        title="Lookup member savings balance",
        description=transcript.goal,
        status="draft",
        app_family=AppFamily(id="summit_core_mis", vendor="summit", surface_kind="web", entry_path="/"),
        contract=Contract(
            inputs=inputs,
            outputs=outputs,
            business_outcomes=[
                BusinessOutcome(
                    code="member_not_found",
                    when="Search returns no matching member",
                    signals=[Signal(kind="alert_contains", text="No member found")],
                ),
                BusinessOutcome(
                    code="permission_denied",
                    when="Member record is locked or operator lacks permission",
                    signals=[Signal(kind="alert_contains", text="Access denied")],
                ),
                BusinessOutcome(
                    code="session_expired",
                    when="The core ended the operator session",
                    signals=[Signal(kind="alert_contains", text="session has expired")],
                ),
            ],
        ),
        risk="read_only",
        steps=steps,
        success=Checkpoint(kind="outputs_present", names=["savings_balance"]),
        recovery=[
            RecoveryRule(
                id="dismiss_maintenance",
                when=Signal(kind="alert_contains", text="Scheduled maintenance"),
                op="click",
                target=Target(
                    control_id="dismiss_maintenance",
                    primary=Locator(by="role", role="button", name="Dismiss", exact=True),
                ),
                max_times=1,
            ),
            RecoveryRule(
                id="session_expired",
                when=Signal(kind="alert_contains", text="session has expired"),
                op="hard_failure",
                failure_code="session_expired",
            ),
        ],
        provenance=Provenance(
            recorded_at=utcnow(),
            source_run_id=transcript.run_id,
            model=transcript.model,
        ),
    )


def _fallbacks(entry: CatalogEntry, control_id: str, inputs: dict[str, str]) -> list[Locator]:
    out: list[Locator] = []
    if control_id in {"open_member_link"} or entry.role == "link":
        out.append(
            Locator(
                by="row_link",
                cell_equals_input="member_id",
                link_name=entry.name if entry.name in {"Open", "Select"} else None,
                frame=entry.frame,
            )
        )
    if entry.role == "textbox":
        out.append(Locator(by="label", text=entry.name, frame=entry.frame))
        out.append(Locator(by="role", role="textbox", name=entry.name, exact=False, frame=entry.frame))
    if entry.role == "button":
        out.append(Locator(by="role", role="button", name=entry.name, exact=False, frame=entry.frame))
    return out
