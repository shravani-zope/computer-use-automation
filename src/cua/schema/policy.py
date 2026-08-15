from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Policy(BaseModel):
    allowed_hosts: list[str] = Field(default_factory=lambda: ["127.0.0.1", "localhost"])
    allowed_url_prefixes: list[str] = Field(default_factory=list)
    allowed_actions: list[str] = Field(
        default_factory=lambda: ["click", "fill", "press", "extract", "dismiss", "wait", "done", "escalate"]
    )
    risky_name_substrings: list[str] = Field(
        default_factory=lambda: ["submit", "confirm", "post", "transfer", "open sub-account", "close account"]
    )
    irreversible_name_substrings: list[str] = Field(
        default_factory=lambda: ["close account", "post transaction", "wire", "delete"]
    )
    on_risky: Literal["allow", "flag", "escalate", "block"] = "escalate"
    on_irreversible: Literal["allow", "flag", "escalate", "block"] = "block"
    on_off_allowlist: Literal["block"] = "block"
    deny_name_substrings: list[str] = Field(
        default_factory=lambda: ["log off", "log out", "sign off"]
    )
