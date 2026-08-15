# Computer-use automation — interface.ai take-home

The model discovers. The artifact is the capability. Deterministic replay is how an AI agent invokes it in production.

This repo is a vertical slice of that idea against a local stand-in for a legacy credit-union servicing console (frameset, nested tables, no test IDs, runtime exceptions). It is not a product, and it is not wired to any real institution.

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev
uv run playwright install chromium
cp .env.example .env   # add OPENAI_API_KEY only if you want live discovery
```

Replay, tests, and the human-handoff machinery do **not** need a model key. Live discovery does (`OPENAI_API_KEY`, optional `OPENAI_BASE_URL` / `CUA_MODEL`).

## Demo path

Start the stand-in core in one terminal:

```bash
uv run cua serve
# Summit Core MIS on http://127.0.0.1:8765
```

**1. Discover** (LLM in the loop — needs a key):

```bash
uv run cua discover \
  --goal "Look up member 10001 and read their current savings balance" \
  --target http://127.0.0.1:8765 \
  --input member_id=10001 \
  --artifact capabilities/lookup_member_savings_balance.json
```

**2. Replay** (no LLM — this is the production path):

```bash
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=10001
```

**3. Business outcomes, not crashes:**

```bash
# no such member
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=99999

# record locked
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json --input member_id=10002
```

**4. Recoverable interstitial:**

```bash
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json \
  --input member_id=10001 --input interstitial=1
```

**5. Same capability, second tenant (label overlay):**

```bash
uv run cua replay --artifact capabilities/lookup_member_savings_balance.json \
  --input member_id=10001 --tenant riverside
```

**6. Agent-facing catalog:**

```bash
uv run cua catalog
uv run cua invoke lookup_member_savings_balance --input member_id=10001
```

A seed artifact already lives at `capabilities/lookup_member_savings_balance.json`, so steps 2–6 work before you run discovery. Discovery overwrites it and records provenance (model, run id).

## Human handoff

Automation and a human share one live browser session. Control is a file on disk, not a chat message.

```bash
# discovery, headed, so the operator can actually use the window
CUA_HEADED=1 uv run cua discover --goal "..." --target http://127.0.0.1:8765 --input member_id=10001 --headed
```

When the agent yields:

```bash
uv run cua operator list
uv run cua operator show --session <id>
# use the still-open browser (red banner = operator owns the session)
uv run cua operator resume --session <id> --note "dismissed the MFA prompt"
# or
uv run cua operator abort --session <id> --note "cannot proceed"
```

`--auto-operator` exists for tests: it dismisses a known maintenance dialog and returns control. That is not the production operator.

## Tests

```bash
uv run pytest
```

## Layout

| Path | What |
|---|---|
| `apps/core_servicing/` | Local Summit Core MIS stand-in |
| `src/cua/schema/` | Artifact + result contracts |
| `src/cua/surface/` | Playwright a11y adapter (the only web-specific seam) |
| `src/cua/agent/` | Discovery loop + compiler |
| `src/cua/replay/` | Deterministic executor + tenant overlays |
| `src/cua/safety/` | Allowlist, risk classes, redaction |
| `src/cua/hitl/` | Control transfer |
| `capabilities/` | Saved artifacts |
| `tenants/riverside/overlay.json` | Per-tenant locator overrides |
| `evidence/` | Discovery + replay logs |
| `REPORT.md` | Design write-up |

## Config

| Env | Purpose |
|---|---|
| `OPENAI_API_KEY` | Live discovery |
| `OPENAI_BASE_URL` | OpenAI-compatible proxy (OpenRouter, Azure, vLLM) |
| `CUA_MODEL` | Default `gpt-4o-mini` |
| `CUA_HEADED` | Headed Chromium |
| `CUA_APP_PORT` | Stand-in port, default `8765` |

Keep secrets out of artifacts and git. `.env` is gitignored.
