from pathlib import Path

from cua.safety.policy import check_decision, load_policy, redact_text
from cua.schema.artifact import Artifact
from cua.schema.runtime import AgentDecision, CatalogEntry


def test_canonical_artifact_validates() -> None:
    cap = Artifact.from_path("capabilities/lookup_member_savings_balance.json")
    assert cap.id == "lookup_member_savings_balance"
    assert cap.steps[0].source.kind == "input"
    assert cap.steps[0].source.name == "member_id"
    assert any(o.code == "member_not_found" for o in cap.contract.business_outcomes)
    ids = [s.target.control_id for s in cap.steps if s.target]
    assert "member_search_input" in ids


def test_redact_account_and_token() -> None:
    raw = "posted to SV-10001-01 with Bearer eyJabc.def.ghi"
    out = redact_text(raw)
    assert "SV-10001-01" not in out
    assert "eyJabc" not in out
    assert "[REDACTED:account]" in out


def test_policy_blocks_logoff_and_unknown_action() -> None:
    policy = load_policy(Path("policies/default.json"))
    entry = CatalogEntry(ref="e1", role="link", name="Log Off", clickable=True)
    decision = AgentDecision(thought="nope", action="click", ref="e1")
    gate = check_decision(decision, entry, "http://127.0.0.1:8765/", policy)
    assert gate and gate.startswith("block:")

    other = AgentDecision(thought="x", action="click", ref="e2")
    off = check_decision(other, CatalogEntry(ref="e2", role="link", name="Open"), "https://evil.example/", policy)
    assert off and "allowlisted" in off
