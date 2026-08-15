"""LLM decide step. OpenAI-compatible; swap the client, keep the contract."""

from __future__ import annotations

import json
import os
from typing import Protocol

from openai import OpenAI

from cua.schema.runtime import AgentDecision, Observation

SYSTEM = """You operate a legacy bank back-office UI through an accessibility catalog.

Rules:
- You see controls as refs (e1, e2, ...). Act by ref.
- Prefer fill/click on the work frame, never Log Off.
- Parameterize: if a typed value came from an input parameter, set value_from_input to that name and still include value so it can be typed.
- Give every acted-on control a stable control_id in snake_case (e.g. member_search_input, search_button, open_member_link).
- When the goal is met, action=done and put extracted values in done_outputs.
- If you see an alert that is a legitimate business result (no member found, access denied, session expired), action=done with business_outcome set to member_not_found | permission_denied | session_expired.
- If you are stuck, looping, or the next step is risky/irreversible, action=escalate with escalate_reason.
- thought must not repeat secrets or full account numbers.
- One action per turn.
"""


class LLM(Protocol):
    def decide(
        self,
        *,
        goal: str,
        inputs: dict[str, str],
        outputs_wanted: list[str],
        observation: Observation,
        history: list[str],
    ) -> AgentDecision: ...


class OpenAICompatLLM:
    def __init__(self, model: str | None = None) -> None:
        kwargs = {}
        base = os.environ.get("OPENAI_BASE_URL")
        if base:
            kwargs["base_url"] = base
        self.client = OpenAI(**kwargs)
        self.model = model or os.environ.get("CUA_MODEL", "gpt-4o-mini")

    def decide(
        self,
        *,
        goal: str,
        inputs: dict[str, str],
        outputs_wanted: list[str],
        observation: Observation,
        history: list[str],
    ) -> AgentDecision:
        user = {
            "goal": goal,
            "inputs": inputs,
            "outputs_wanted": outputs_wanted,
            "recent_actions": history[-8:],
            "observation": observation.summary_for_model(),
        }
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": SYSTEM},
                {
                    "role": "user",
                    "content": (
                        "Respond with JSON matching this shape:\n"
                        "{\n"
                        '  "thought": str,\n'
                        '  "action": "click"|"fill"|"press"|"extract"|"dismiss"|"wait"|"done"|"escalate",\n'
                        '  "ref": str|null,\n'
                        '  "value": str|null,\n'
                        '  "value_from_input": str|null,\n'
                        '  "key": str|null,\n'
                        '  "extracts": [{"output": str, "ref": str}],\n'
                        '  "done_outputs": {str: str},\n'
                        '  "business_outcome": str|null,\n'
                        '  "escalate_reason": str|null,\n'
                        '  "control_id": str|null\n'
                        "}\n\n"
                        + json.dumps(user)
                    ),
                },
            ],
        )
        content = response.choices[0].message.content or "{}"
        data = json.loads(content)
        return AgentDecision.model_validate(data)


class ScriptedLLM:
    """Deterministic stand-in for tests and CI. Same contract as a live model."""

    def __init__(self, decisions: list[AgentDecision]) -> None:
        self._q = list(decisions)

    def decide(self, **_: object) -> AgentDecision:
        if not self._q:
            return AgentDecision(thought="script exhausted", action="escalate", escalate_reason="scripted llm exhausted")
        return self._q.pop(0)
