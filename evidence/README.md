# Evidence

Replay logs in `runs/` were captured against the local Summit Core stand-in. They do not call a model.

| Path | What |
|---|---|
| `lookup_member_savings_balance.json` | Canonical capability artifact |
| `runs/replay-success/` | Happy path, member `10001` → balance `4218.55` |
| `runs/replay-not-found/` | `business_outcome: member_not_found` |
| `runs/replay-permission-denied/` | `business_outcome: permission_denied` |
| `runs/replay-interstitial/` | Recoverable maintenance dialog, then success |
| `runs/replay-session-expired/` | `hard_failure: session_expired` |
| `runs/replay-riverside-overlay/` | Same artifact, Riverside labels |

**Live discovery** (LLM in the loop) is required by the brief and is *not* in this folder until you run:

```bash
uv run python -m apps.core_servicing   # other terminal
uv run cua discover \
  --goal "Look up member 10001 and read their current savings balance" \
  --target http://127.0.0.1:8765 \
  --input member_id=10001
```

That writes `evidence/runs/discovery-<id>/` (events + result + compiled artifact) using your `OPENAI_API_KEY`. Copy or leave it here; do not commit the key.

Logs are redacted. `result.json` holds the contract the calling agent receives (including sensitive outputs).
