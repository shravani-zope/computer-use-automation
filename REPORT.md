# REPORT

## 1. Architecture

Two execution modes share one session and one surface, and they do not share a decision-maker.

Discovery is an LLM observe → decide → act loop against a live UI. Its only durable output is a **capability artifact** — a typed, versioned contract, not a model transcript. Replay walks that artifact with no model in the loop. That is the path an agent product would call in production: cheap, reviewable, and debuggable.

The process is a CLI plus a headed or headless browser. I did not introduce queues, workers, or a control plane service. At this scope they would hide the actual design. The seams that matter are already explicit:

- **Surface** (`WebSurface.observe` / `act`) is the only place that knows about Playwright. The artifact talks in accessibility locators and logical `control_id`s, not CSS.
- **Policy** gates every decision and every navigation, in both modes.
- **Control plane** (`sessions/<id>/control.json`) is who may act on the live browser. Discovery, replay, and the operator CLI all go through it.
- **Evidence** is append-only JSONL plus a screenshot on failure. Logs are redacted; artifacts store parameter *bindings*, not values.

The stand-in app is a frameset "Summit Core MIS" with two tenants. It exists so the interesting failures (not-found, permission denied, interstitial, session expiry, hostile DOM) are reproducible without touching a real core.

Trade-off: a single process cannot survive a crash mid-handoff. A durable session store and a CDP endpoint are already there; promoting them to a service is mechanical.

## 2. Artifact schema

The artifact is an agent-invocable capability. Reviewers (human or model) should be able to answer: what does it need, what does it do, what can it return, how will we know it worked.

- `contract.inputs` / `outputs` — typed, with a `sensitive` flag. Replay binds inputs per invocation. `member_id` is a parameter; it is never baked into a locator name except via `name_from_input` / `cell_equals_input`.
- `contract.business_outcomes` — declared results the caller must handle (`member_not_found`, `permission_denied`, `session_expired`). These are not failures.
- `steps[]` — ordered ops (`fill`, `click`, `extract`, …). Each target has a logical `control_id` plus a primary locator and fallbacks. Locators are accessibility-first: `role` + accessible name + frame. Table structure (`row_link`, `cell_pair`) covers the "no accessible name, just a grid" case that shows up in real cores.
- `success` — a checkpoint, usually "required outputs present", so a click that silently no-ops cannot count as success.
- `recovery[]` — deterministic recipes for known interruptions (dismiss maintenance; treat session expiry as a hard failure).
- `app_family` — vendor product identity, not a tenant. Tenant differences live in overlays keyed by `control_id`.
- `provenance` — enough to know which discovery run produced this. The raw transcript is discarded on purpose.

I kept CSS/XPath out of the primary path. They work until the first skinning change across tenants. Role + name is the same idea we would use on a desktop accessibility tree.

## 3. Determinism & error handling

Replay never asks the model what to do. It resolves locators, applies recovery rules, then classifies the page:

1. **Recoverable** — known interstitial. Click Dismiss, once, then continue. Logged as `recovery`, not as a failure.
2. **Business outcome** — an alert the contract declared. Return `kind=business_outcome` with a code. The caller (the agent product) decides whether that is "done" or "try another member".
3. **Hard failure** — locator miss, missing required output, session expiry, policy block. Result includes `step_id`, `error_code`, `expected`, `observed`, and a screenshot.

Waiting is boring on purpose: `domcontentloaded` plus a short cap. Legacy cores often never reach network idle; waiting forever is how replays look hung.

Secondary drift (a renamed button on one tenant) is handled by fallbacks and by overlays, not by re-prompting. A miss still fails loudly — silent "best effort" clicks are how you post the wrong transaction.

## 4. Heterogeneity & multi-tenant

**Surface abstraction.** The recorded flow is a list of logical actions on named controls. Perception and actuation sit behind `observe` / `act`. A desktop adapter would emit the same `CatalogEntry` (role, name, nth) from UI Automation / AXAPI and resolve the same `Target` schema. The artifact does not mention DOM nodes. Frames are just a `frame` field; on desktop that becomes a window/process qualifier.

**Multi-tenant reuse.** Hundreds of institutions run the same vendor product. The artifact is owned by `app_family`, not by tenant. Each tenant supplies:

- `base_url` (an input, not a locator)
- an overlay map `control_id → Locator` for chrome that actually differs (`Member Number` vs `Member #`, `Search` vs `Find`)

Lakeside is the base recording. Riverside is the same capability with `tenants/riverside/overlay.json`. We do not re-record the flow.

Drift detection is replay: a `locator_miss` on a `control_id` is the unit of work for a specialist (or a bounded re-discovery of that one control). Version the overlay, not the whole playbook, until the happy path itself changes.

## 5. Escalation & handoff

Stuck is detected, not hoped away: policy on a risky control, repeated identical actions, model `escalate`, max steps, or a replay condition with no recovery rule.

Yielding does three things: write an `InterventionRequest` (goal, step, url, screenshot, why), set `control.owner = human` with a generation counter, and leave the **same** browser open. The headed window is the operator surface; a red banner says so. `cua operator resume|abort` flips ownership back. Generation exists so a stale resume cannot clobber a newer transfer.

After resume, automation re-observes. It does not assume the page is where it left it. Human actions are recorded as a `human` step plus the operator note. We mock the console, not the seam: a real co-browser would sit on the same `control.json`, `intervention.json`, and CDP port.

## 6. Safety

- Allowlisted hosts and action types. Off-allowlist navigation is a hard stop, not a warning.
- Controls whose names look like session teardown (`Log Off`) are denied. Irreversible names (`Close Account`, `Wire`) are blocked; merely risky names escalate to a human. Read-only lookup never hits that path — that is a feature of choosing the first capability carefully.
- Credentials do not go through the model. This demo starts already signed on; production would inject operator credentials in an auth hook before discovery starts.
- Artifacts store `source.kind = input` bindings. Logs redact account-shaped tokens, SSNs, bearer tokens, and fields marked `sensitive`. Screenshots on failure still contain whatever is on screen; in production they would be encrypted, TTL'd, and not shipped in git. The stand-in uses obviously fake members so evidence can be committed.

Limits: allowlists are string/host based, not a full workflow policy engine. A control named innocuously that posts a transfer would not be classified irreversible. That is the next layer (step-level risk declared in the artifact, plus an approval state), not something I faked in CSS.

## 7. Cuts

Left out on purpose:

- A real operator GUI / co-browse (CLI + live window is the handoff).
- A desktop surface implementation (the adapter interface is the design).
- Queues, multi-tenant routing, artifact registries as a service.
- Gating unattended replay on `draft → approved` (the field exists; nothing enforces it).
- Bounded LLM repair of a single failed replay step.
- Screenshot vaulting and field-level image redaction.
- Login/MFA as an agent-visible flow.

I would build next, in order: approval + canary replays before a capability goes unattended; overlay learning from `locator_miss`; an MCP/tool surface over `cua catalog` / `cua invoke` for the agent product; then a desktop adapter behind the same schema.
