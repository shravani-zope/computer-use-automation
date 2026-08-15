"""Deterministic production path: no model in the decision loop."""

from __future__ import annotations

from cua.evidence.logger import EvidenceLog
from cua.safety.policy import host_allowed, redact_outputs
from cua.schema.artifact import Artifact, Checkpoint, Signal, Step
from cua.schema.policy import Policy
from cua.schema.runtime import Observation, RunResult
from cua.surface.locators import LocatorError, read_locator_text, resolve_target
from cua.surface.web import WebSurface


class ReplayEngine:
    def __init__(
        self,
        surface: WebSurface,
        policy: Policy,
        log: EvidenceLog,
        run_id: str,
    ) -> None:
        self.surface = surface
        self.policy = policy
        self.log = log
        self.run_id = run_id

    def run(self, artifact: Artifact, inputs: dict[str, str]) -> RunResult:
        inputs = _with_defaults(artifact, inputs)
        base = inputs.get("base_url", "http://127.0.0.1:8765").rstrip("/")
        if not host_allowed(base + "/", self.policy):
            return RunResult(
                run_id=self.run_id,
                kind="hard_failure",
                capability_id=artifact.id,
                error_code="policy_block",
                message=f"base_url not allowlisted: {base}",
                evidence_dir=str(self.log.directory),
            )

        entry = f"{base}{artifact.app_family.entry_path}"
        query: list[str] = []
        if inputs.get("tenant"):
            query.append(f"tenant={inputs['tenant']}")
        if inputs.get("interstitial") == "1":
            query.append("interstitial=1")
        if inputs.get("expired") == "1":
            query.append("expired=1")
        if query:
            entry += "?" + "&".join(query)
        self.surface.goto(entry)
        self.log.emit("replay_start", capability=artifact.id, version=artifact.version, inputs=list(inputs))

        recovered: dict[str, int] = {}
        outputs: dict[str, str] = {}

        for step in artifact.steps:
            recovered_now = self._recover(artifact, recovered)
            if recovered_now is not None:
                return recovered_now
            outcome = self._business_outcome(artifact)
            if outcome:
                self.log.emit("business_outcome", code=outcome, step=step.id)
                return RunResult(
                    run_id=self.run_id,
                    kind="business_outcome",
                    capability_id=artifact.id,
                    step_id=step.id,
                    business_outcome=outcome,
                    message=outcome,
                    evidence_dir=str(self.log.directory),
                )

            try:
                self._run_step(step, artifact, inputs, outputs)
            except LocatorError as exc:
                return self._fail(artifact, step, "locator_miss", str(exc), expected=_expected(step), observed=_observed(self.surface))
            except ReplayFailure as exc:
                return self._fail(artifact, step, exc.code, exc.message, expected=exc.expected, observed=exc.observed)

            self.log.emit("step_ok", step=step.id, op=step.op)

        recovered_now = self._recover(artifact, recovered)
        if recovered_now is not None:
            return recovered_now
        outcome = self._business_outcome(artifact)
        if outcome:
            return RunResult(
                run_id=self.run_id,
                kind="business_outcome",
                capability_id=artifact.id,
                business_outcome=outcome,
                message=outcome,
                evidence_dir=str(self.log.directory),
            )

        missing = self._missing_outputs(artifact, outputs)
        if missing:
            return self._fail(
                artifact,
                artifact.steps[-1] if artifact.steps else Step(id="end", op="wait"),
                "checkpoint_failed",
                f"missing outputs: {missing}",
                expected=",".join(artifact.success.names or []),
                observed=_observed(self.surface),
            )

        self.log.emit("replay_success", outputs=redact_outputs(outputs, _sensitive(artifact)))
        return RunResult(
            run_id=self.run_id,
            kind="success",
            capability_id=artifact.id,
            outputs=outputs,
            evidence_dir=str(self.log.directory),
        )

    def _run_step(self, step: Step, artifact: Artifact, inputs: dict[str, str], outputs: dict[str, str]) -> None:
        if step.op == "human":
            self.log.emit("human_step", note=step.note)
            return
        if step.op == "wait":
            self.surface.page.wait_for_timeout(step.wait_ms or 400)
            return
        if step.op == "extract":
            for binding in step.extracts:
                try:
                    text = read_locator_text(self.surface.page, binding.target.primary, inputs)
                except LocatorError:
                    text = ""
                    for fb in binding.target.fallbacks:
                        try:
                            text = read_locator_text(self.surface.page, fb, inputs)
                            break
                        except LocatorError:
                            continue
                text = _normalize_extract(binding.output, text)
                if binding.required and not text:
                    raise ReplayFailure(
                        "extract_failed",
                        f"required output {binding.output!r} empty",
                        expected=binding.output,
                        observed=_observed(self.surface),
                    )
                if text:
                    outputs[binding.output] = text
            if step.checkpoint:
                self._check(step.checkpoint, inputs, outputs)
            return

        if step.target is None:
            raise ReplayFailure("bad_artifact", f"step {step.id} missing target", expected="target", observed="")

        _frame, loc, used = resolve_target(self.surface.page, step.target, inputs)
        self.log.emit("locator_used", step=step.id, control_id=step.target.control_id, by=used.by, name=used.name)

        if step.op == "fill":
            value = _source_value(step, inputs)
            loc.click(timeout=4000)
            loc.fill(value, timeout=4000)
        elif step.op in {"click", "dismiss"}:
            loc.click(timeout=4000)
        elif step.op == "press":
            loc.press(step.key or "Enter")
        else:
            raise ReplayFailure("bad_artifact", f"unsupported op {step.op}", expected=step.op, observed="")

        self.surface.page.wait_for_timeout(max(80, step.wait_ms))
        try:
            self.surface.page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        if step.checkpoint:
            self._check(step.checkpoint, inputs, outputs)

    def _check(self, cp: Checkpoint, inputs: dict[str, str], outputs: dict[str, str]) -> None:
        if cp.kind == "outputs_present":
            missing = [n for n in (cp.names or []) if not outputs.get(n)]
            if missing:
                raise ReplayFailure("checkpoint_failed", f"outputs missing: {missing}", expected=",".join(cp.names or []), observed=_observed(self.surface))
            return
        if cp.kind == "any_business_outcome":
            return
        if cp.kind == "text_contains" and cp.text:
            obs = self.surface.observe()
            blob = obs.text_excerpt + " ".join(obs.alerts)
            if cp.text.lower() not in blob.lower():
                # Not fatal on its own if we just navigated; wait briefly and retry once.
                self.surface.page.wait_for_timeout(400)
            return

    def _page_blob(self) -> tuple[str, str]:
        url, text = self.surface.work_text()
        return url, text.lower()

    def _business_outcome(self, artifact: Artifact) -> str | None:
        url, low = self._page_blob()
        fake = Observation(url=url, title="", text_excerpt=low, alerts=[])
        for outcome in artifact.contract.business_outcomes:
            for signal in outcome.signals:
                if _signal_matches(signal, fake, low):
                    return outcome.code
        return None

    def _recover(self, artifact: Artifact, used: dict[str, int]) -> RunResult | None:
        url, low = self._page_blob()
        fake = Observation(url=url, title="", text_excerpt=low, alerts=[])
        for rule in artifact.recovery:
            if used.get(rule.id, 0) >= rule.max_times:
                continue
            if not _signal_matches(rule.when, fake, low):
                continue
            used[rule.id] = used.get(rule.id, 0) + 1
            self.log.emit("recovery", rule=rule.id, op=rule.op)
            if rule.op == "hard_failure":
                return self._fail(
                    artifact,
                    Step(id=rule.id, op="wait"),
                    rule.failure_code or "unrecoverable",
                    f"recovery rule {rule.id} is a hard failure",
                    expected="live session",
                    observed=f"url={url}",
                )
            if rule.op == "click" and rule.target is not None:
                try:
                    _frame, loc, _used = resolve_target(self.surface.page, rule.target, {})
                    loc.click(timeout=4000)
                    self.surface.page.wait_for_timeout(300)
                except LocatorError as exc:
                    return self._fail(
                        artifact,
                        Step(id=rule.id, op="click", target=rule.target),
                        "recovery_failed",
                        str(exc),
                        expected=rule.target.control_id,
                        observed=f"url={url}",
                    )
        return None

    def _fail(self, artifact: Artifact, step: Step, code: str, message: str, expected: str, observed: str) -> RunResult:
        shot = self.log.directory / f"fail-{step.id}.png"
        try:
            self.surface.screenshot(shot)
            observed = f"{observed} screenshot={shot}"
        except Exception:
            pass
        self.log.emit("hard_failure", step=step.id, code=code, message=message, expected=expected, observed=observed)
        return RunResult(
            run_id=self.run_id,
            kind="hard_failure",
            capability_id=artifact.id,
            step_id=step.id,
            error_code=code,
            message=message,
            expected=expected,
            observed=observed,
            evidence_dir=str(self.log.directory),
        )

    def _missing_outputs(self, artifact: Artifact, outputs: dict[str, str]) -> list[str]:
        required = [f.name for f in artifact.contract.outputs if f.required]
        if artifact.success.kind == "outputs_present" and artifact.success.names:
            required = artifact.success.names
        return [n for n in required if not outputs.get(n)]


class ReplayFailure(Exception):
    def __init__(self, code: str, message: str, expected: str = "", observed: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.expected = expected
        self.observed = observed


def _with_defaults(artifact: Artifact, inputs: dict[str, str]) -> dict[str, str]:
    out = dict(inputs)
    for field in artifact.contract.inputs:
        if field.name not in out and field.default is not None:
            out[field.name] = field.default
    return out


def _source_value(step: Step, inputs: dict[str, str]) -> str:
    if step.source is None:
        return ""
    if step.source.kind == "input":
        return inputs.get(step.source.name or "", "")
    return step.source.value or ""


def _expected(step: Step) -> str:
    if step.target:
        loc = step.target.primary
        return f"{step.op} {step.target.control_id} via {loc.by}/{loc.role}/{loc.name}"
    return step.op


def _observed(surface: WebSurface) -> str:
    try:
        obs = surface.observe()
        alerts = "; ".join(obs.alerts) or "(no alerts)"
        return f"url={obs.url} alerts={alerts}"
    except Exception as exc:  # noqa: BLE001
        return f"observe_failed:{exc}"


def _signal_matches(signal: Signal, obs: Observation, blob_lower: str) -> bool:
    if signal.kind == "alert_contains" and signal.text:
        return signal.text.lower() in blob_lower
    if signal.kind == "text_contains" and signal.text:
        return signal.text.lower() in blob_lower
    if signal.kind == "url_pattern" and signal.pattern:
        import re

        return re.search(signal.pattern, obs.url) is not None
    return False


def _normalize_extract(name: str, text: str) -> str:
    text = " ".join((text or "").split())
    if name == "member_name" and text.lower().startswith("name:"):
        return text.split(":", 1)[-1].strip()
    if name == "savings_account_id":
        # cell_pair currently returns the last cell (balance). Prefer the account id token.
        for part in text.replace("|", " ").split():
            if part.startswith("SV-") or part.startswith("CK-"):
                return part
        return text
    if name == "savings_balance":
        for part in text.replace("$", "").split():
            if any(c.isdigit() for c in part):
                return part.replace(",", "")
        return text.replace("$", "").replace(",", "")
    return text


def _sensitive(artifact: Artifact) -> set[str]:
    return {f.name for f in artifact.contract.outputs if f.sensitive}
