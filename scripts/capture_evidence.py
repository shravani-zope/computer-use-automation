#!/usr/bin/env python3
"""Capture replay evidence against the local stand-in. Does not call an LLM."""

from __future__ import annotations

import shutil
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apps.core_servicing.server import serve
from cua.evidence.logger import EvidenceLog
from cua.replay.engine import ReplayEngine
from cua.replay.overlay import apply_overlay, overlay_for_tenant
from cua.safety.policy import load_policy
from cua.schema.artifact import Artifact
from cua.surface.web import WebSurface

ROOT = Path("evidence/runs")


def _run(label: str, app_url: str, inputs: dict[str, str], tenant: str | None = None) -> None:
    dest = ROOT / label
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    cap = Artifact.from_path("capabilities/lookup_member_savings_balance.json")
    if tenant:
        inputs = {**inputs, "tenant": tenant}
        cap = apply_overlay(cap, overlay_for_tenant(tenant))
    inputs = {"base_url": app_url, **inputs}
    log = EvidenceLog(dest)
    surface = WebSurface.launch(headed=False)
    try:
        result = ReplayEngine(surface, load_policy("policies/default.json"), log, label).run(cap, inputs)
    finally:
        surface.close()
    (dest / "result.json").write_text(result.to_json() + "\n", encoding="utf-8")
    print(f"{label:28} {result.kind:20} {result.business_outcome or result.error_code or 'ok'}")


def main() -> None:
    httpd = serve("127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://{httpd.server_address[0]}:{httpd.server_address[1]}"
    try:
        _run("replay-success", url, {"member_id": "10001"})
        _run("replay-not-found", url, {"member_id": "99999"})
        _run("replay-permission-denied", url, {"member_id": "10002"})
        _run("replay-interstitial", url, {"member_id": "10001", "interstitial": "1"})
        _run("replay-session-expired", url, {"member_id": "10001", "expired": "1"})
        _run("replay-riverside-overlay", url, {"member_id": "10001"}, tenant="riverside")
    finally:
        httpd.shutdown()
    shutil.copy("capabilities/lookup_member_savings_balance.json", "evidence/lookup_member_savings_balance.json")
    print("wrote evidence/runs/* and evidence/lookup_member_savings_balance.json")


if __name__ == "__main__":
    main()
