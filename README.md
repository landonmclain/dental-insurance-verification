# Dental Insurance Verification

A working pipeline that turns a photo of a **dental insurance card** into a verified
eligibility result and a plain-English benefit summary.

> **No real patient data.** Every card in this repo is synthetically generated.
> This is a HIPAA-minded demo, not a production system.

**Built on [Stedi](https://stedi.com).** Eligibility runs through Stedi's real-time
270/271 API. The mock fixtures in this repo are small, hand-authored approximations
of the sandbox examples Stedi publishes in its
[eligibility mock requests](https://stedi.com/docs/healthcare/api-reference/mock-requests-eligibility-checks)
docs.

**Why local-first.** The original plan for this project was a local-only system: the
pipeline runs on your machine, the vision model runs on your GPU, and the only
external call is the eligibility request to Stedi, an API-first clearinghouse. Cloud providers
(OpenRouter, OpenAI) are an option for the demo because every card in this repo is
synthetic — there is no PHI. In production the story stays local.

## The demo

![Insurance Verify demo](docs/demo.gif)

A web app: pick a sample card, hit **Send for verification**, and watch the pipeline
run in real time — *reading card → validating → sending for verification → done* —
then get a plain-English benefit summary back. The status strip shows the backend
actually working, not a fake animation.

The result panel shows, in order:

- **OCR read** — a collapsible fold with exactly what the vision model read off the
  card (member ID, group, payer, plan, subscriber), with confidence.
- **Ask** — a grounded Q&A chat over the run's parsed 271 (llm and live tiers).
- **Benefit summary** — the patient's coverage and per-category benefits at a glance.
- **Benefit coverage** — every covered / not-covered procedure code the 271 reports.
- **Raw 271 response** — the full response, formatted as X12 segments and as JSON.

If the 271 comes back as **medical** coverage, the demo shows a scope warning
("this appears to be a medical card, not dental") above the result, and the run's
summarize span is flagged `WARNING` in the trace.

### Audit log

Every server action is recorded in one **tamper-evident, append-only audit stream**
(`data/state/audit.jsonl`, gitignored). Each line carries `seq`, timestamp,
`card_id` / `job_id`, the W3C `trace_id`, a category, status (`ok` / `error` /
`refused`), duration, and — for external calls — the full request and response
bodies (e.g. the raw X12 sent to and received from Stedi). Each line's hash covers
its content plus the previous line's hash, so editing or deleting any recorded line
breaks the chain. Set `IV_AUDIT_KEY` to make it a keyed HMAC chain.

Categories: `ui.action` (user-triggered verify/ask), `pipeline.stage`,
`stedi.eligibility`, `model.call`, `model.ask`, and `http.request` — a catch-all
line per backend request (method, path, status code, duration). Reads exclude
`http.request` by default so the frontend's own polling doesn't bury the events.

The **Audit log** page (`/audit`, linked from the demo header) shows the stream
newest-first, grouped by day, with a chain-integrity banner, filters by card and
category, page size and prev/next paging, and expandable rows for the recorded
bodies. The same data is available from the API:

| Endpoint | Returns |
|---|---|
| `GET /audit` | Filtered page (`category` repeatable, `card_id`, `job_id`, `trace_id`, `status`, `since`, `limit`, `offset`) |
| `GET /audit/raw` | The newest `n` lines (tail), same card/category filters |
| `GET /audit/events` | Milestones only — an executive summary per card run |
| `GET /audit/verify` | Hash-chain check: `{ok, break_at_seq}` |

### Tracing

Each request opens one trace; its id is echoed in the `X-Trace-Id` response header
and stamped on every audit line it produced. Card runs get a root span with child
spans per pipeline stage and model call. When an OTLP endpoint and Langfuse keys
are configured, spans ship over OTLP to [Langfuse](https://langfuse.com) (which can
run locally), so one id ties a raw audit line to its Langfuse trace. With no
tracing config, nothing is exported and traces stay on the machine.

## How it works

```
card photo ──► extract (VLM: local model server, OpenRouter, or OpenAI)
   ──► validate (payer lookup, ID formats, cross-field checks)
   ──► 270 request ──► (mock 271 / Stedi sandbox)
   ──► summarize ──► plain-English benefit summary
```

Eligibility goes through Stedi's
[Real-Time Eligibility Check JSON endpoint](https://stedi.com/docs/healthcare/api-reference/post-eligibility-check):
`mock` answers locally, `live` sends the 270 to Stedi.

One flag, `IV_MODE`, bundles every backend switch into three tiers. A tier without
its keys fails fast at startup — nothing silently falls back to mock:

| Tier | Keys | Extraction | Eligibility | Q&A chat |
|---|---|---|---|---|
| `mock` (default) | none | card sidecar answer key, no model | deterministic mock 271 | off |
| `llm` | model provider keys | real VLM OCR | mock 271 | on |
| `live` | Stedi + model provider keys | real VLM OCR | real Stedi 270/271 (production key) | on |

A Stedi test key returns only Stedi's published mock requests; `live` sends real 270s
and needs a production Stedi account.

Models are chosen by prefix: `openrouter:` routes to OpenRouter, `openai:` to OpenAI,
`local:` (or a bare model name) to a local model server speaking the OpenAI
chat-completions format. Local models need no key. All tiers share the same schemas,
validators, and pipeline.

## Quick start

```bash
# Backend (FastAPI pipeline + SSE event stream)
uv sync
cp .env.example .env   # then fill in keys; mock needs none, llm needs the key for
# each model provider its models use, live adds STEDI_API_KEY
uv run uvicorn insurance_verify.api:app --port 8000

# Frontend (Next.js demo) — in another terminal
cd frontend
npm install
npm run dev -- -p 3100
```

Open http://localhost:3100, pick a sample card, and hit **Send for verification**.

Generate a batch of synthetic cards with ground truth:

```bash
uv run python -m synth.generate --count 5 --out synth/output
```

## Configuration

Every option is documented in [`.env.example`](.env.example). The env vars:

| Env var | Default | Purpose |
|---|---|---|
| `IV_MODE` | `mock` | The tier flag: `mock` / `llm` / `live` |
| `IV_VISION_MODEL` | `openai:gpt-6-luna` | Vision model for real OCR; prefix picks the provider, a bare name the local server |
| `IV_ASK_MODEL` | `openai:gpt-6-luna` | Text model for the Q&A chat, same prefix rule |
| `IV_LOCAL_URL` | `http://localhost:11434/v1` | Local model server (OpenAI-compatible endpoint root) |
| `IV_OPENROUTER_API_KEY` | — | OpenRouter key (falls back to `OPENROUTER_API_KEY`); required when a model uses `openrouter:` |
| `IV_OPENAI_API_KEY` | — | OpenAI key (falls back to `OPENAI_API_KEY`); required when a model uses `openai:` |
| `STEDI_API_KEY` | — | Stedi API key; required for `live` (production account) |
| `IV_DATA_DIR` | `synth/output` | Generated card output directory |
| `IV_CONFIDENCE_THRESHOLD` | `0.7` | Confidence below which a card escalates to human review |
| `IV_AUDIT_PATH` | `data/state/audit.jsonl` | The append-only audit stream |
| `IV_AUDIT_KEY` | — | Key for the audit hash chain (keyed HMAC); unset means plain sha256 |
| `IV_OTEL_EXPORT_ENDPOINT` | — | OTLP traces endpoint (falls back to `OTLP_ENDPOINT`), e.g. Langfuse's `/api/public/otel/v1/traces` |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | — | Langfuse keys; tracing is on only when these and the endpoint are all set |
| `LANGFUSE_BASE_URL` | `http://localhost:3000` | Langfuse UI root, for linking trace ids |

## Privacy

Every card in the repo is synthetic. This is a HIPAA-minded demo, not a
compliance claim: production eligibility calls through a clearinghouse require a
BAA and the deploying organization's policies.

The sample cards and 271 fixtures use the same fictional patient, payer IDs, and
provider NPI as the sandbox examples Stedi publishes in its docs — no real
coverage data, and no Stedi responses captured for publication.

## Repo layout

```
insurance-verify/
  README.md            # demo, architecture
  docs/                # demo media (demo.gif)
  src/insurance_verify/
    schemas/           # Pydantic models: card, 270/271, benefit summary
    extract/           # VLM extraction (local server / OpenRouter / OpenAI)
    benefits/          # 271 parser, CDT/STC code maps
    eligibility/       # mock 270/271 server, Stedi sandbox client
    summarize/         # 271 to plain-English benefit summary
    pipeline.py        # plain-Python orchestration tying it together
    events.py          # real-time pipeline event stream (SSE)
    audit.py           # tamper-evident, hash-chained audit stream
    observability.py   # OpenTelemetry spans over OTLP (Langfuse), env-gated
    api.py             # FastAPI app: /verify, /ask, /events/{job_id}, /audit/*
  data/cards/          # committed synthetic sample cards + ground-truth sidecars
  data/state/          # runtime state (audit stream) — gitignored
  frontend/            # Next.js demo: card picker, live status, result, /audit page
  synth/               # card templates, generator
```
