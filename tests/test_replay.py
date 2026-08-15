from pathlib import Path

from cua.agent.compiler import Transcript, Turn, compile_artifact
from cua.agent.llm import ScriptedLLM
from cua.agent.loop import DiscoveryRunner, new_ids, write_session_meta
from cua.evidence.logger import EvidenceLog
from cua.replay.engine import ReplayEngine
from cua.replay.overlay import apply_overlay, overlay_for_tenant
from cua.safety.policy import load_policy
from cua.schema.artifact import Artifact
from cua.schema.runtime import ActResult, AgentDecision, CatalogEntry, Observation
from cua.session.store import SessionStore
from cua.surface.web import WebSurface
from tests.heuristic import lookup_heuristic


def _replay(app_url: str, inputs: dict[str, str], tmp_path: Path, tenant: str | None = None) -> object:
    cap = Artifact.from_path("capabilities/lookup_member_savings_balance.json")
    if tenant:
        inputs = {**inputs, "tenant": tenant}
        cap = apply_overlay(cap, overlay_for_tenant(tenant))
    inputs = {"base_url": app_url, **inputs}
    policy = load_policy("policies/default.json")
    log = EvidenceLog(tmp_path / "run")
    surface = WebSurface.launch(headed=False)
    try:
        return ReplayEngine(surface, policy, log, "test").run(cap, inputs)
    finally:
        surface.close()


def test_replay_success(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "10001"}, tmp_path)
    assert result.kind == "success"
    assert result.outputs["savings_balance"] == "4218.55"
    assert result.outputs["savings_account_id"] == "SV-10001-01"
    assert "Rivera" in result.outputs["member_name"]


def test_replay_member_not_found(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "99999"}, tmp_path)
    assert result.kind == "business_outcome"
    assert result.business_outcome == "member_not_found"


def test_replay_permission_denied(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "10002"}, tmp_path)
    assert result.kind == "business_outcome"
    assert result.business_outcome == "permission_denied"


def test_replay_interstitial_recovery(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "10001", "interstitial": "1"}, tmp_path)
    assert result.kind == "success"
    assert result.outputs["savings_balance"] == "4218.55"


def test_replay_session_expired_is_hard_failure(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "10001", "expired": "1"}, tmp_path)
    assert result.kind == "hard_failure"
    assert result.error_code == "session_expired"


def test_riverside_overlay(app_url: str, tmp_path: Path) -> None:
    result = _replay(app_url, {"member_id": "10001"}, tmp_path, tenant="riverside")
    assert result.kind == "success"
    assert result.outputs["savings_balance"] == "4218.55"


def test_compiler_parameterizes_member_id() -> None:
    obs = Observation(
        url="http://x/",
        title="t",
        catalog=[CatalogEntry(ref="e1", role="textbox", name="Member Number", editable=True, frame="work")],
    )
    turn = Turn(
        observation=obs,
        decision=AgentDecision(
            thought="fill",
            action="fill",
            ref="e1",
            value="10001",
            value_from_input="member_id",
            control_id="member_search_input",
        ),
        result=ActResult(ok=True),
    )
    artifact = compile_artifact(
        Transcript(
            run_id="r",
            goal="lookup",
            target_url="http://x/",
            inputs={"member_id": "10001"},
            outputs_wanted=["savings_balance"],
            model="test",
            turns=[turn],
        )
    )
    fill = artifact.steps[0]
    assert fill.source.kind == "input"
    assert fill.source.name == "member_id"
    assert fill.source.value is None


def test_discovery_loop_heuristic(app_url: str, tmp_path: Path) -> None:
    class Heuristic:
        def decide(self, **kwargs):
            return lookup_heuristic(**kwargs)

    policy = load_policy("policies/default.json")
    session_id, run_id = new_ids()
    log = EvidenceLog(tmp_path / "disc")
    store = SessionStore(tmp_path / "sessions")
    surface = WebSurface.launch(headed=False)
    write_session_meta(store, session_id, run_id, app_url, False, None)
    try:
        result, artifact = DiscoveryRunner(
            surface, Heuristic(), policy, log, store, session_id, run_id, max_steps=10, stuck_timeout_s=5
        ).run(
            goal="Look up the member and read their savings balance",
            target_url=app_url,
            inputs={"member_id": "10001"},
            outputs_wanted=["savings_balance"],
            model_name="heuristic",
        )
    finally:
        surface.close()
    assert result.kind == "success"
    assert artifact is not None
    assert artifact.steps[0].source.kind == "input"


def test_hitl_auto_operator(app_url: str, tmp_path: Path) -> None:
    llm = ScriptedLLM(
        [
            AgentDecision(thought="stuck on purpose", action="escalate", escalate_reason="test intervention"),
            AgentDecision(thought="after human", action="done", done_outputs={"savings_balance": "skip"}),
        ]
    )
    policy = load_policy("policies/default.json")
    session_id, run_id = new_ids()
    log = EvidenceLog(tmp_path / "hitl")
    store = SessionStore(tmp_path / "sessions")
    surface = WebSurface.launch(headed=False)
    write_session_meta(store, session_id, run_id, app_url, False, None)
    try:
        runner = DiscoveryRunner(
            surface, llm, policy, log, store, session_id, run_id, max_steps=6, auto_operator=True, stuck_timeout_s=10
        )
        result, _artifact = runner.run(
            goal="lookup",
            target_url=app_url,
            inputs={"member_id": "10001"},
            outputs_wanted=["savings_balance"],
            model_name="scripted",
        )
    finally:
        surface.close()
    assert result.kind in {"success", "business_outcome"}
    events = (tmp_path / "hitl" / "events.jsonl").read_text(encoding="utf-8")
    assert "escalate" in events
    assert "resume" in events
