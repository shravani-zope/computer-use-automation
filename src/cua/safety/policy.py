"""Allowlist, risk classification, and sensitive-data redaction."""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from cua.schema.policy import Policy
from cua.schema.runtime import AgentDecision, CatalogEntry

_ACCOUNT_RE = re.compile(r"\b[A-Z]{2}-\d{4,}-\d{2}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_MONEY_RE = re.compile(r"\$?\d{1,3}(?:,\d{3})*(?:\.\d{2})\b")
_TOKEN_RE = re.compile(r"\b(?:sk-|Bearer |eyJ)[A-Za-z0-9._\-]{8,}\b")

_SENSITIVE_NAMES = {"password", "ssn", "token", "secret", "authorization"}


def load_policy(path: str | Path | None = None) -> Policy:
    if path is None:
        candidate = Path("policies/default.json")
        if not candidate.exists():
            return Policy()
        path = candidate
    return Policy.model_validate_json(Path(path).read_text(encoding="utf-8"))


def host_allowed(url: str, policy: Policy) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if host not in policy.allowed_hosts:
        return False
    if not policy.allowed_url_prefixes:
        return True
    for prefix in policy.allowed_url_prefixes:
        if prefix.startswith("http"):
            # Match by hostname so tenant ports (and pytest's ephemeral port) are fine.
            if urlparse(prefix).hostname == host:
                return True
        elif url.startswith(prefix) or (parsed.path or "/").startswith(prefix):
            return True
    return False


def _hay(name: str) -> str:
    return (name or "").strip().lower()


def classify_control_risk(name: str, policy: Policy) -> str:
    n = _hay(name)
    if any(s in n for s in policy.irreversible_name_substrings):
        return "irreversible"
    if any(s in n for s in policy.risky_name_substrings):
        return "risky"
    return "safe"


def denied_control(name: str, policy: Policy) -> bool:
    n = _hay(name)
    return any(s in n for s in policy.deny_name_substrings)


def check_decision(
    decision: AgentDecision,
    entry: CatalogEntry | None,
    current_url: str,
    policy: Policy,
) -> str | None:
    """Return a block/escalate reason, or None if the action may proceed."""
    if decision.action not in policy.allowed_actions:
        return f"block: action {decision.action!r} is not on the allowlist"
    if not host_allowed(current_url, policy):
        return f"block: url host is not allowlisted: {current_url}"
    if entry is not None and denied_control(entry.name, policy):
        return f"block: control {entry.name!r} is denied (session teardown)"
    if entry is None:
        return None
    risk = classify_control_risk(entry.name, policy)
    if risk == "irreversible":
        if policy.on_irreversible == "block":
            return f"block: irreversible control {entry.name!r}"
        if policy.on_irreversible == "escalate":
            return f"escalate: irreversible control {entry.name!r} needs a human"
    if risk == "risky":
        if policy.on_risky == "block":
            return f"block: risky control {entry.name!r}"
        if policy.on_risky == "escalate":
            return f"escalate: risky control {entry.name!r} needs a human"
    return None


def redact_text(text: str, extra: list[str] | None = None) -> str:
    if not text:
        return text
    out = _TOKEN_RE.sub("[REDACTED:token]", text)
    out = _SSN_RE.sub("[REDACTED:ssn]", out)
    out = _ACCOUNT_RE.sub("[REDACTED:account]", out)
    for value in extra or []:
        if value and len(value) >= 3:
            out = out.replace(value, "[REDACTED]")
    return out


def redact_outputs(outputs: dict[str, str], sensitive_fields: set[str]) -> dict[str, str]:
    redacted: dict[str, str] = {}
    for k, v in outputs.items():
        if k.lower() in _SENSITIVE_NAMES or k in sensitive_fields:
            redacted[k] = "[REDACTED]"
        elif k.endswith("balance") or k.endswith("amount"):
            redacted[k] = _MONEY_RE.sub("[REDACTED:money]", v)
            if redacted[k] == v:
                redacted[k] = "[REDACTED:money]"
        else:
            redacted[k] = redact_text(v)
    return redacted


def dump_json_redacted(payload: dict, path: Path, sensitive_values: list[str] | None = None) -> None:
    text = json.dumps(payload, indent=2)
    path.write_text(redact_text(text, extra=sensitive_values), encoding="utf-8")
