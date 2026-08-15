from cua.schema.runtime import AgentDecision, Observation


def lookup_heuristic(
    *,
    goal: str,
    inputs: dict[str, str],
    outputs_wanted: list[str],
    observation: Observation,
    history: list[str],
) -> AgentDecision:
    """Observation-aware stand-in used in tests. Not a substitute for live discovery evidence."""
    alerts = " ".join(observation.alerts).lower()
    blob = (observation.text_excerpt or "").lower()
    if "no member found" in alerts or "no member found" in blob:
        return AgentDecision(thought="search miss is a business outcome", action="done", business_outcome="member_not_found")
    if "access denied" in alerts or "access denied" in blob:
        return AgentDecision(thought="locked record", action="done", business_outcome="permission_denied")
    if "session has expired" in alerts:
        return AgentDecision(thought="session died", action="done", business_outcome="session_expired")

    for e in observation.catalog:
        if e.role == "button" and e.name.strip().lower() == "dismiss":
            return AgentDecision(thought="maintenance interstitial", action="click", ref=e.ref, control_id="dismiss_maintenance")

    for e in observation.catalog:
        if e.role == "row" and e.name.lower().startswith("savings"):
            parts = [p.strip() for p in e.name.split("|")]
            name = ""
            for n in observation.catalog:
                if n.role == "heading" and n.name.lower().startswith("member"):
                    name = n.name
            return AgentDecision(
                thought="accounts table is visible",
                action="done",
                done_outputs={
                    "member_name": name,
                    "savings_account_id": parts[1] if len(parts) > 2 else "",
                    "savings_balance": parts[-1] if parts else "",
                },
            )

    for e in observation.catalog:
        if e.role == "link" and e.name.lower() in {"open", "select"}:
            return AgentDecision(thought="open member", action="click", ref=e.ref, control_id="open_member_link")

    for e in observation.catalog:
        if e.editable and "member" in e.name.lower():
            already_filled = any(h.startswith("fill") for h in history)
            if not (e.value or "").strip() and not already_filled:
                return AgentDecision(
                    thought="fill search",
                    action="fill",
                    ref=e.ref,
                    value=inputs.get("member_id", ""),
                    value_from_input="member_id",
                    control_id="member_search_input",
                )

    for e in observation.catalog:
        if e.role == "button" and e.name.lower() in {"search", "find"}:
            return AgentDecision(thought="run inquiry", action="click", ref=e.ref, control_id="search_button")

    return AgentDecision(thought="cannot proceed", action="escalate", escalate_reason="heuristic has no matching control")
