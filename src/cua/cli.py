from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Optional

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from cua.safety.policy import load_policy, redact_outputs

load_dotenv()

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Computer-use automation: discover, replay, escalate.")
operator_app = typer.Typer(no_args_is_help=True, help="Human-in-the-loop control of a live session.")
app.add_typer(operator_app, name="operator")
console = Console()


def _parse_inputs(pairs: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in pairs or []:
        if "=" not in raw:
            raise typer.BadParameter(f"expected name=value, got {raw!r}")
        k, v = raw.split("=", 1)
        out[k] = v
    return out


@app.command()
def serve(
    host: str = "127.0.0.1",
    port: int = typer.Option(int(os.environ.get("CUA_APP_PORT", 8765))),
) -> None:
    """Run the Summit Core MIS stand-in (legacy frameset servicing console)."""
    import sys
    from pathlib import Path as _Path

    sys.path.insert(0, str(_Path.cwd()))
    from apps.core_servicing.server import serve as serve_app

    httpd = serve_app(host, port)
    console.print(f"Summit Core MIS on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        console.print("stopped")
    finally:
        httpd.server_close()


@app.command()
def discover(
    goal: str = typer.Option(..., "--goal", help="Natural-language goal"),
    target: str = typer.Option("http://127.0.0.1:8765", "--target"),
    input: list[str] = typer.Option(None, "--input", help="name=value (repeatable)"),
    artifact_out: Path = typer.Option(Path("capabilities/lookup_member_savings_balance.json"), "--artifact"),
    headed: bool = typer.Option(False, "--headed"),
    auto_operator: bool = typer.Option(False, "--auto-operator", help="Dismiss known interstitials without a human"),
    max_steps: int = typer.Option(12, "--max-steps"),
    policy_path: Path = typer.Option(Path("policies/default.json"), "--policy"),
) -> None:
    """LLM observe→decide→act loop. Writes a reusable capability artifact on success."""
    if not os.environ.get("OPENAI_API_KEY"):
        console.print("OPENAI_API_KEY is not set. Replay works without a model; discovery does not.")
        console.print("Put it in .env or export it, then re-run. See .env.example.")
        raise typer.Exit(1)
    from cua.agent.llm import OpenAICompatLLM
    from cua.agent.loop import DiscoveryRunner, new_ids, write_session_meta
    from cua.evidence.logger import EvidenceLog, new_run_dir
    from cua.session.store import SessionStore
    from cua.surface.web import WebSurface

    inputs = _parse_inputs(input)
    inputs.setdefault("member_id", "10001")
    outputs_wanted = ["member_name", "savings_account_id", "savings_balance"]
    policy = load_policy(policy_path)
    session_id, run_id = new_ids()
    evidence = new_run_dir("discovery", run_id)
    log = EvidenceLog(evidence, extra_redact=[inputs.get("password", "")])
    store = SessionStore()
    headed = headed or os.environ.get("CUA_HEADED") == "1"
    surface = WebSurface.launch(headed=headed, cdp_port=9222 if headed else None)
    write_session_meta(store, session_id, run_id, target, headed, 9222 if headed else None)
    llm = OpenAICompatLLM()
    console.print(f"[bold]discovery[/bold] session={session_id} run={run_id} model={llm.model}")
    try:
        runner = DiscoveryRunner(
            surface, llm, policy, log, store, session_id, run_id,
            max_steps=max_steps, auto_operator=auto_operator,
        )
        result, artifact = runner.run(
            goal=goal,
            target_url=target,
            inputs=inputs,
            outputs_wanted=outputs_wanted,
            model_name=llm.model,
            capability_id=artifact_out.stem,
        )
    finally:
        surface.close()

    (evidence / "result.json").write_text(result.to_json(), encoding="utf-8")
    _print_result(result)
    if artifact:
        artifact_out.parent.mkdir(parents=True, exist_ok=True)
        artifact_out.write_text(artifact.to_json() + "\n", encoding="utf-8")
        (evidence / "artifact.json").write_text(artifact.to_json() + "\n", encoding="utf-8")
        console.print(f"wrote artifact [green]{artifact_out}[/green]")
    if result.kind != "success":
        raise typer.Exit(1)


@app.command()
def replay(
    artifact: Path = typer.Option(Path("capabilities/lookup_member_savings_balance.json"), "--artifact"),
    input: list[str] = typer.Option(None, "--input", help="name=value (repeatable)"),
    headed: bool = typer.Option(False, "--headed"),
    policy_path: Path = typer.Option(Path("policies/default.json"), "--policy"),
    tenant: Optional[str] = typer.Option(None, "--tenant"),
) -> None:
    """Replay a saved capability with no LLM in the decision loop."""
    from cua.replay.engine import ReplayEngine
    from cua.replay.overlay import apply_overlay, overlay_for_tenant
    from cua.schema.artifact import Artifact
    from cua.evidence.logger import EvidenceLog, new_run_dir
    from cua.surface.web import WebSurface

    cap = Artifact.from_path(artifact)
    inputs = _parse_inputs(input)
    if tenant:
        inputs["tenant"] = tenant
    cap = apply_overlay(cap, overlay_for_tenant(inputs.get("tenant")))
    policy = load_policy(policy_path)
    run_id = uuid.uuid4().hex[:10]
    evidence = new_run_dir("replay", run_id)
    log = EvidenceLog(evidence)
    headed = headed or os.environ.get("CUA_HEADED") == "1"
    surface = WebSurface.launch(headed=headed)
    try:
        result = ReplayEngine(surface, policy, log, run_id).run(cap, inputs)
    finally:
        surface.close()
    (evidence / "result.json").write_text(result.to_json(), encoding="utf-8")
    _print_result(result)
    if result.kind == "hard_failure":
        raise typer.Exit(2)
    if result.kind == "business_outcome":
        raise typer.Exit(0)


@app.command()
def invoke(
    capability: str = typer.Argument(..., help="Capability id (filename stem under capabilities/)"),
    input: list[str] = typer.Option(None, "--input"),
    tenant: Optional[str] = typer.Option(None, "--tenant"),
) -> None:
    """Agent-facing entry: look up a capability by name and replay it."""
    path = Path("capabilities") / f"{capability}.json"
    if not path.exists():
        console.print(f"unknown capability {capability!r}. try: cua catalog")
        raise typer.Exit(1)
    replay.callback(artifact=path, input=input, headed=False, policy_path=Path("policies/default.json"), tenant=tenant)  # type: ignore[union-attr]


@app.command()
def catalog() -> None:
    """List callable capabilities (the agent-facing catalog)."""
    table = Table(title="capabilities")
    table.add_column("id")
    table.add_column("title")
    table.add_column("status")
    table.add_column("inputs")
    root = Path("capabilities")
    for path in sorted(root.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        inputs = ", ".join(f["name"] for f in data.get("contract", {}).get("inputs", []) if f.get("required"))
        table.add_row(data.get("id", path.stem), data.get("title", ""), data.get("status", ""), inputs)
    console.print(table)


@operator_app.command("list")
def operator_list() -> None:
    from cua.session.store import SessionStore

    store = SessionStore()
    paused = store.list_paused()
    if not paused:
        console.print("no sessions waiting for a human")
        return
    for sid in paused:
        req = store.read_intervention(sid)
        console.print(f"[bold]{sid}[/bold]  {req.reason if req else ''}")
        if req:
            console.print(f"  url={req.url}  screenshot={req.screenshot_path}")


@operator_app.command("show")
def operator_show(session: str = typer.Option(..., "--session")) -> None:
    from cua.session.store import SessionStore

    store = SessionStore()
    req = store.read_intervention(session)
    ctrl = store.read_control(session)
    if req:
        console.print(req.model_dump_json(indent=2))
    console.print(ctrl.model_dump_json(indent=2))


@operator_app.command("resume")
def operator_resume(
    session: str = typer.Option(..., "--session"),
    note: str = typer.Option("operator resumed", "--note"),
) -> None:
    from cua.hitl.operator import resume

    resume(session, note)
    console.print(f"control returned to agent for session {session}")


@operator_app.command("abort")
def operator_abort(
    session: str = typer.Option(..., "--session"),
    note: str = typer.Option("operator aborted", "--note"),
) -> None:
    from cua.hitl.operator import abort

    abort(session, note)
    console.print(f"aborted session {session}")


def _print_result(result) -> None:
    console.print(f"[bold]{result.kind}[/bold]  {result.message or result.business_outcome or ''}")
    if result.outputs:
        console.print(redact_outputs(result.outputs, {"member_name", "savings_balance", "savings_account_id"}))
        console.print("(raw outputs returned to caller; logs are redacted)")
        console.print(result.outputs)
    if result.error_code:
        console.print(f"error_code={result.error_code} step={result.step_id}")
        console.print(f"expected: {result.expected}")
        console.print(f"observed: {result.observed}")
    if result.evidence_dir:
        console.print(f"evidence: {result.evidence_dir}")
