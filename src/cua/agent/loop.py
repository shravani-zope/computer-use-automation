"""Goal-driven observe → decide → act loop against a live surface."""

from __future__ import annotations

import uuid

from cua.agent.compiler import Transcript, Turn, compile_artifact
from cua.agent.llm import LLM
from cua.evidence.logger import EvidenceLog
from cua.hitl.control import ControlPlane
from cua.safety.policy import check_decision, redact_outputs
from cua.schema.artifact import Artifact
from cua.schema.policy import Policy
from cua.schema.runtime import AgentDecision, Observation, RunResult
from cua.schema.session import SessionMeta
from cua.session.store import SessionStore
from cua.surface.web import WebSurface


class DiscoveryRunner:
    def __init__(
        self,
        surface: WebSurface,
        llm: LLM,
        policy: Policy,
        log: EvidenceLog,
        store: SessionStore,
        session_id: str,
        run_id: str,
        *,
        max_steps: int = 12,
        stuck_timeout_s: float = 600.0,
        auto_operator: bool = False,
    ) -> None:
        self.surface = surface
        self.llm = llm
        self.policy = policy
        self.log = log
        self.store = store
        self.session_id = session_id
        self.run_id = run_id
        self.max_steps = max_steps
        self.stuck_timeout_s = stuck_timeout_s
        self.auto_operator = auto_operator
        self.plane = ControlPlane(store, session_id)

    def run(
        self,
        *,
        goal: str,
        target_url: str,
        inputs: dict[str, str],
        outputs_wanted: list[str],
        model_name: str | None,
        capability_id: str | None = None,
    ) -> tuple[RunResult, Artifact | None]:
        self.surface.goto(_entry_url(target_url, inputs))
        transcript = Transcript(
            run_id=self.run_id,
            goal=goal,
            target_url=target_url,
            inputs=inputs,
            outputs_wanted=outputs_wanted,
            model=model_name,
        )
        history: list[str] = []
        signatures: list[str] = []
        collected: dict[str, str] = {}

        for step_i in range(1, self.max_steps + 1):
            obs = self.surface.observe()
            self.log.emit("observe", step=step_i, url=obs.url, alerts=obs.alerts, catalog_size=len(obs.catalog))
            decision = self.llm.decide(
                goal=goal,
                inputs=inputs,
                outputs_wanted=outputs_wanted,
                observation=obs,
                history=history,
            )
            self.log.emit(
                "decide",
                step=step_i,
                action=decision.action,
                ref=decision.ref,
                control_id=decision.control_id,
                thought=decision.thought,
                value_from_input=decision.value_from_input,
                business_outcome=decision.business_outcome,
            )

            if decision.action == "fill" and decision.value_from_input and not decision.value:
                decision.value = inputs.get(decision.value_from_input, "")

            entry = obs.by_ref(decision.ref) if decision.ref else None
            gate = check_decision(decision, entry, obs.url, self.policy)
            if gate:
                self.log.emit("policy", step=step_i, gate=gate)
                if gate.startswith("block:"):
                    return (
                        RunResult(
                            run_id=self.run_id,
                            kind="hard_failure",
                            step_id=f"d{step_i}",
                            error_code="policy_block",
                            message=gate,
                            observed=obs.url,
                            evidence_dir=str(self.log.directory),
                        ),
                        None,
                    )
                if gate.startswith("escalate:"):
                    decision = AgentDecision(
                        thought=decision.thought,
                        action="escalate",
                        escalate_reason=gate,
                    )

            sig = f"{decision.action}:{decision.ref}:{decision.value_from_input or decision.value or ''}"
            signatures.append(sig)
            if signatures[-3:].count(sig) >= 3:
                decision = AgentDecision(
                    thought="loop detected",
                    action="escalate",
                    escalate_reason="repeated the same action three times",
                )

            if decision.action == "escalate":
                result, artifact = self._escalate(
                    obs=obs,
                    reason=decision.escalate_reason or "stuck",
                    step_id=f"d{step_i}",
                    goal=goal,
                    transcript=transcript,
                    collected=collected,
                    outputs_wanted=outputs_wanted,
                    capability_id=capability_id,
                )
                if result.kind != "success":
                    return result, artifact
                history.append("human resumed")
                continue

            if decision.action == "done":
                collected.update(decision.done_outputs)
                transcript.final_outputs = collected
                transcript.business_outcome = decision.business_outcome
                self.log.emit("done", outputs=redact_outputs(collected, {"member_name", "savings_balance", "savings_account_id"}), outcome=decision.business_outcome)
                if decision.business_outcome:
                    return (
                        RunResult(
                            run_id=self.run_id,
                            kind="business_outcome",
                            business_outcome=decision.business_outcome,
                            message=decision.business_outcome,
                            evidence_dir=str(self.log.directory),
                        ),
                        None,
                    )
                artifact = compile_artifact(transcript, capability_id=capability_id)
                return (
                    RunResult(
                        run_id=self.run_id,
                        kind="success",
                        capability_id=artifact.id,
                        outputs=collected,
                        evidence_dir=str(self.log.directory),
                    ),
                    artifact,
                )

            act = self.surface.act(decision, obs)
            self.log.emit("act", step=step_i, ok=act.ok, error=act.error)
            transcript.turns.append(Turn(observation=obs, decision=decision, result=act))
            collected.update(act.extracted)
            history.append(f"{decision.action} {decision.ref or ''} {decision.control_id or ''}".strip())
            if not act.ok:
                shot = self.log.directory / f"fail-step-{step_i}.png"
                self.surface.screenshot(shot)
                return (
                    RunResult(
                        run_id=self.run_id,
                        kind="hard_failure",
                        step_id=f"d{step_i}",
                        error_code="act_failed",
                        message=act.error or "action failed",
                        expected=f"{decision.action} {decision.ref}",
                        observed=str(shot),
                        evidence_dir=str(self.log.directory),
                    ),
                    None,
                )

        shot = self.log.directory / "fail-max-steps.png"
        self.surface.screenshot(shot)
        return (
            RunResult(
                run_id=self.run_id,
                kind="hard_failure",
                error_code="max_steps",
                message=f"exceeded {self.max_steps} steps without completing the goal",
                observed=str(shot),
                evidence_dir=str(self.log.directory),
            ),
            None,
        )

    def _escalate(
        self,
        *,
        obs: Observation,
        reason: str,
        step_id: str,
        goal: str,
        transcript: Transcript,
        collected: dict[str, str],
        outputs_wanted: list[str],
        capability_id: str | None,
    ) -> tuple[RunResult, Artifact | None]:
        shot = self.log.directory / "intervention.png"
        self.surface.screenshot(shot)
        req = self.plane.yield_to_human(
            run_id=self.run_id,
            reason=reason,
            observation=obs,
            step_id=step_id,
            goal=goal,
            screenshot_path=str(shot),
        )
        self.log.emit("escalate", reason=reason, intervention=req.model_dump())
        self.surface.inject_operator_banner(self.session_id)

        if self.auto_operator:
            self._auto_dismiss_or_resume()
        try:
            control = self.plane.wait_for_return(timeout_s=self.stuck_timeout_s)
        except TimeoutError:
            return (
                RunResult(
                    run_id=self.run_id,
                    kind="escalated",
                    step_id=step_id,
                    error_code="hitl_timeout",
                    message=reason,
                    evidence_dir=str(self.log.directory),
                ),
                None,
            )
        self.surface.remove_operator_banner()
        if control.command == "abort":
            return (
                RunResult(
                    run_id=self.run_id,
                    kind="cancelled",
                    step_id=step_id,
                    message=control.note or reason,
                    evidence_dir=str(self.log.directory),
                ),
                None,
            )
        transcript.turns.append(
            Turn(
                observation=obs,
                decision=AgentDecision(thought="human", action="escalate", escalate_reason=reason),
                result=self.surface.act(AgentDecision(thought="noop", action="wait"), obs),
                human_note=control.note,
            )
        )
        self.log.emit("resume", note=control.note)
        return (
            RunResult(run_id=self.run_id, kind="success", message="resumed", evidence_dir=str(self.log.directory)),
            None,
        )

    def _auto_dismiss_or_resume(self) -> None:
        """Test/demo operator: dismiss a known interstitial, then return control."""
        obs = self.surface.observe()
        for entry in obs.catalog:
            if entry.role == "button" and entry.name.strip().lower() == "dismiss":
                self.surface.act(
                    AgentDecision(thought="auto operator dismiss", action="click", ref=entry.ref),
                    obs,
                )
                break
        self.plane.resume("auto-operator dismissed interstitial or continued")


def _entry_url(target_url: str, inputs: dict[str, str]) -> str:
    tenant = inputs.get("tenant")
    if tenant:
        sep = "&" if "?" in target_url else "?"
        if "tenant=" not in target_url:
            return f"{target_url}{sep}tenant={tenant}"
    return target_url


def new_ids() -> tuple[str, str]:
    run_id = uuid.uuid4().hex[:10]
    session_id = uuid.uuid4().hex[:10]
    return session_id, run_id


def write_session_meta(store: SessionStore, session_id: str, run_id: str, target_url: str, headed: bool, cdp_port: int | None) -> None:
    from cua.evidence.logger import utcnow

    store.write_meta(
        SessionMeta(
            session_id=session_id,
            run_id=run_id,
            target_url=target_url,
            headed=headed,
            cdp_port=cdp_port,
            created_at=utcnow(),
        )
    )
    from cua.schema.session import ControlState

    store.write_control(session_id, ControlState(owner="agent"))
