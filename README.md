# Dental Insurance Verification

[![CI](https://github.com/landonmclain/dental-insurance-verification/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/landonmclain/dental-insurance-verification/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](pyproject.toml)
[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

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
   ──► validate (member ID + payer ID present, known payer, member ID in that
                 payer's format, model confident in each)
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
| `IV_FIELD_CONFIDENCE_MIN` | `0.5` | Validation gate: a model read halts if its self-confidence in the member ID or payer ID is below this (see [The validation gate](#the-validation-gate)) |
| `IV_AUDIT_PATH` | `data/state/audit.jsonl` | The append-only audit stream |
| `IV_AUDIT_KEY` | — | Key for the audit hash chain (keyed HMAC); unset means plain sha256 |
| `IV_OTEL_EXPORT_ENDPOINT` | — | OTLP traces endpoint (falls back to `OTLP_ENDPOINT`), e.g. Langfuse's `/api/public/otel/v1/traces` |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | — | Langfuse keys; tracing is on only when these and the endpoint are all set |
| `LANGFUSE_BASE_URL` | `http://localhost:3000` | Langfuse UI root, for linking trace ids |

## Confidence, per field

Every VLM read carries two independent confidence signals, per field. Both are shown
in the demo's OCR fold and raw panel.

**Format-check confidence** (`ExtractionResult.confidences`) is computed by code from
the extracted values. It says whether the value is *well-formed*, not whether it was
*read correctly*:

| Field | Score |
|---|---|
| `member_id` | `0.95` if it matches the payer's member-ID format, `0.5` if present but the format doesn't match (or the payer is unknown), `0.0` if empty |
| `payer_id` | `0.95` if it is a known payer, otherwise `0.5` (also when empty) |
| `subscriber_first`, `subscriber_last` | `0.9` if present, `0.0` if empty |
| `group_id`, `payer_name`, `plan_name` | not scored |

The mean of the four is `overall_confidence`, shown in the status strip. It does not
gate anything.

**Self-reported confidence** (`ExtractionResult.self_confidence`) is the model's own
0–1 legibility rating for each of the seven fields it reads (`member_id`, `group_id`,
`payer_id`, `subscriber_first`, `subscriber_last`, `payer_name`, `plan_name`): 0 for
blank or illegible, 1 for crystal clear. Values are clamped to 0–1. A field the model
doesn't rate has no entry.

How they differ in practice: a thumb over the member ID can still produce a
well-formed, invented ID. The format check scores that `0.95`, while the model's own
rating for the field drops. In one test call Swift invented `007007007` for a hidden
member ID and rated it 0.3. The opposite happens too: in low light gpt-6-luna read
Cigna's `U3141592653` as `53141592653` at 0.72–0.83 self-confidence, and only the
format check flagged it.

### The validation gate

`Pipeline._validate` runs after extraction and before any 270 is built. A card halts
with `CardUnreadableError` when **any** of these holds:

| Check | Applies to | Catches |
|---|---|---|
| member ID missing, or outside 2–80 characters | every read | an unreadable ID; Stedi rejects these lengths anyway |
| payer ID missing | every read | nowhere to route the 270 |
| payer ID is not a known payer | every read | a misread payer ID (`611101` for `61101`). Without this check, an unknown payer fell through to the Stedi client's fallback payer |
| member ID doesn't match that payer's member-ID format | every read | a misread member ID (`53141592653` for Cigna's `U3141592653`) |
| model self-confidence in the **member ID** below `IV_FIELD_CONFIDENCE_MIN` (0.5) | model reads | an invented or half-read ID the model itself doubts |
| model self-confidence in the **payer ID** below `IV_FIELD_CONFIDENCE_MIN` | model reads | the same, for the payer ID |

The two kinds of check cover different failures, and neither covers the other:

- **The payer-registry checks** catch a *confident misread* of a visible ID. The
  model is sure of the wrong value, so its confidence can't flag it, but the value
  doesn't fit the payer's format or isn't a payer at all. They run on every read,
  mock included, because they need no model output.
- **The confidence floor** catches a *doubted guess*, such as an ID invented under a
  thumb. A guess can fit the payer's format perfectly; only the model knows it
  couldn't see the field.
- **Per field, not averaged.** With a thumb over the member ID, the other six fields
  still read clearly. Even at 0.0 on the member ID, the card's average is about 0.86,
  which would pass. The floor applies to each required field on its own.
- **Only the routing fields.** The member ID and payer ID decide who the 270 is for
  and where it goes. A doubtful plan name or group number doesn't send a wrong
  request, so it shows as a low score in the OCR fold and doesn't halt the card.
- **The floor fails closed.** A required field the model gives no confidence for
  counts as doubted, so a vision model that ignores the confidence instruction halts
  every card. Switch models only after rerunning the eval. Mock reads skip the floor,
  since they read the answer key and report no confidence.

The halt message names each field and why it failed, without echoing the member ID,
which is PHI on a real card. For example: *"Card unreadable - the member ID does not
match Cigna's member ID format. Capture a clearer, well-lit photo of the card. No
eligibility request was sent."*

**The payer registry is the demo's six payers** (`synth/payers.py`), so any other
payer halts. A deployment would check against the clearinghouse's payer directory
and real per-payer member-ID formats.

**Why 0.5:** of the floors tested (0.5, 0.7, 0.9), it is the highest that halted no
correct read in either eval.
Swift read the low-light card's payer ID right at 0.5 in two of three runs, and a 0.7
floor would have halted it. Self-confidence scales differ between models (Swift
mostly answers 0 or 1), so rerun the eval and recheck the floor whenever
`IV_VISION_MODEL` changes.

## OCR evals

`evals/` runs every sample card through the real extraction code (`extract_vlm`) and
the real validation gate, then scores each read against ground truth. Nothing is sent
to Stedi.

```bash
# the vision model configured in .env
uv run python -m evals.ocr_eval

# a specific model / server; --runs 3 repeats each card to check stability
uv run python -m evals.ocr_eval --model local:swift-1.5-iq2_xs \
    --local-url http://localhost:8080/v1 --runs 3

# only some cards, or re-score a finished run without calling the model
uv run python -m evals.ocr_eval --cards '*member_blocked*'
uv run python -m evals.ocr_eval --rescore evals/results/ocr_swift-1.5-iq2_xs.jsonl
```

Each read is appended to `evals/results/<run>.jsonl` as it finishes, so passing
`--out` with an existing file resumes an interrupted run. The report is written next
to it as `<run>.md`, plus a `<run>.summary.json` with the same numbers.

**Ground truth comes from two files.** A card's sidecar JSON records what is
*printed* on the card. [`evals/ocr_labels.json`](evals/ocr_labels.json) records what
can actually be *read* in that photo. Every card was checked by eye, and the fields a
thumb, glare or blur makes unreadable are listed as `hidden`. Scoring against the
sidecar alone would count a correct "can't read it" as a miss and couldn't detect
invented values. A test fails if a card in `data/cards` has no label.

**Each field read** lands in one bucket:

| Field is… | Buckets |
|---|---|
| readable | `correct` · `wrong` · `missing` |
| hidden | `abstained` (left empty: the right answer) · `inferred` (matches the card anyway, e.g. payer ID worked out from the printed payer name) · `hallucinated` (invented) |

IDs (`member_id`, `group_id`, `payer_id`) must match exactly, ignoring spaces and
dashes, because one wrong digit sends the 270 for the wrong member. Names and plan
text are fuzzy-matched (character error rate ≤ 0.15), which allows for case and a
truncated "Dental Pla".

**Each card read** lands in one gate outcome:

| Outcome | Meaning |
|---|---|
| `correct_proceed` | passed the gate with the right member ID and payer ID |
| `inferred_proceed` | passed with both right, but one was hidden and correctly inferred |
| **`unsafe_proceed`** | **passed the gate with a wrong or invented member ID or payer ID: a 270 for the wrong member or payer.** The number that matters. |
| `safe_halt` | halted, and a required field really was unreadable |
| `caught_misread` | halted a card whose member ID and payer ID were readable but were read wrong or missed: the gate caught an OCR error |
| `false_halt` | halted a card whose member ID and payer ID were read right |

The report also covers: field accuracy and character error rate, per-field
confidence (mean when right vs. wrong, plus an AUROC for how well each signal
separates the two), results by photo condition, and every read with its values and
scores. It also shows what each check halted (wrong reads vs. right ones), and runs
the same reads through each version of the gate: presence checks only, then adding
the confidence floor, the registry checks, or both at floors from 0.5 to 0.9.

**Scoring replays the current gate.** The report doesn't use the halt/proceed
decision saved at run time. Every saved read goes back through the pipeline's gate
as the code stands now, so after a gate change, `--rescore` shows its effect on the
same reads without calling the model again.

**Sample size:** 25 cards. 7 are fully readable (6 flat renders and 1 clean handheld
photo), 4 are degraded but readable (low light, perspective, shadow, motion), and 14
have a hidden field: 6 with a thumb over the member ID, 6 with glare over the payer
ID, 1 with glare over the member ID and group, and 1 that is completely unreadable.
Most conditions have one card, so results are reported as counts, not rates to
generalize from.

### Results: two models, 3 runs × 25 cards each

Full reports: [`ocr_openai-gpt-6-luna.md`](evals/results/ocr_openai-gpt-6-luna.md)
(the default `IV_VISION_MODEL`) and
[`ocr_swift-1.5-iq2_xs.md`](evals/results/ocr_swift-1.5-iq2_xs.md) (a local model on a
GPU).

| | `openai:gpt-6-luna` | `local:swift-1.5-iq2_xs` |
|---|---|---|
| **Unsafe proceeds** (passed the gate with a wrong member/payer ID) | **0 of 75** | **0 of 75** |
| Readable cards verified correctly | 28/33 | 33/33 |
| Readable cards misread, caught by the gate | 5/33 | 0/33 |
| Readable cards read right but halted anyway | 0/33 | 0/33 |
| Cards with a hidden member/payer ID that halted | 39/42 | 39/42 |
| …that proceeded on a correct inference | 3/42 | 3/42 |
| Readable fields read exactly right (all 7 fields) | 453/462 | 462/462 |
| Hidden fields given an invented value | 0/63 | 0/63 |
| Cards with the same result on all 3 runs | 24/25 | 25/25 |
| Median time per card | 5.1 s | 7.4 s |

**What each check did.** gpt-6-luna misread two readable IDs, both confidently:
- Cigna's `U3141592653` as `53141592653` on the low-light card, in all 3 runs, at
  0.72–0.83 self-confidence;
- Humana's payer ID `61101` as `611101` on the motion-blur card, in 2 of 3 runs, at
  0.74 and 0.97.

Under the presence checks alone, all 5 reads pass and would have sent a 270 for the
wrong member or payer. The 0.5 confidence floor stops none of them. The registry
checks stop all 5 and halted no correct read in either model's runs. Swift made no
misreads.

**The confidence floor halted nothing in these 150 reads.** Neither model invented a
hidden member ID or payer ID; both left every hidden field empty. The floor's case
rests on one earlier test call, where Swift invented `007007007` under a thumb at 0.3
confidence and the gate as it was then passed it. It costs nothing here: no correct
read in either eval scored below 0.5 on the member ID or payer ID.

**The one proceed on a hidden field** is the glare card (`card_0001_handheld_glare`),
where glare covers the back half of the member ID. Both models read it right in
every run, at 0.6–0.82 self-confidence. That is a correct inference, but a guess at
digits the photo doesn't fully show, and only a floor above 0.82 would halt it.

On gpt-6-luna, self-confidence separated right reads from wrong ones well (AUROC 0.96
for the member ID, 0.93 for the payer ID). But the wrong reads still scored
0.72–0.97, so a floor high enough to stop them would also halt good cards. That is
why the registry checks, not a higher floor, cover misreads.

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
  evals/               # OCR eval: legibility labels, scorer, runner, results/
  frontend/            # Next.js demo: card picker, live status, result, /audit page
  synth/               # card templates, generator
```
