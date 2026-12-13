# Compliance Planner

A service that turns a business scenario into a compliance plan for Indian algorithmic trading rules (SEBI and NSE). Every plan step and every restriction carries a citation (document, page, quote) that is checked mechanically against the source text before it is returned. Claims whose citations fail the check are dropped and counted.

Given a scenario, `POST /v1/plan` returns:

- `plan`: steps, each with a reason and verified citations
- `not_allowed`: restricted items, each with the nearest allowed alternative
- `open_questions`: points the documents do not settle (gaps, non-binding sources, conflicts)
- `usage`: cost, tokens, latency and the model used for each step
- `verification`: claims made, claims dropped, citations checked, failed and relinked

## How it works

1. **Ingestion** (`ingest.py`): the 16 given documents (14 PDFs and 2 Word files, read as given) become 599 page records in `data/processed/pages.jsonl`. Word pages are split where the .docx itself records a page break, so citations to docs 06 and 07 name the given .docx file with page numbers a reader sees in Word.
2. **Document register** (`config/doc_register.yaml`): status of each document (in force, superseded, non-binding) and which document amends which. Superseded documents are never retrieved.
3. **Query step**: a model decides whether the documents cover the scenario at all and writes 3 short search queries. If it says out of scope, the answer is a single open question instead of invented rules, unless the scenario text itself has a strong search match (BM25 score of 20 or more), in which case the planner answers anyway.
4. **Retrieval** (`retrieval.py`): BM25 over in-force and non-binding pages, with light stemming so "directly" matches "Direct". The scenario and the 3 queries are merged round-robin into 12 pages (`PLANNER_TOP_K`). Amending documents (the corrigendum, doc 08, and the glide path, doc 02) are searched on every question and up to 3 of their best pages are added, because they hold the current wording but rank low on their own. Each page is cut to the 900 characters that best match the searches.
5. **Draft step**: a model writes the plan as JSON with a fixed schema (`response_format`; a forced tool call for Anthropic). The `passage` field may only be one of the IDs sent (`P1` to `Pn`). Pages from amending documents are marked `amends=...` and the prompt says to follow and name them.
6. **Verification** (`planner.py`): every quote must be on its page. Quotes with the wrong ID are relinked, near misses are repaired from the same page, and a claim whose quote does not share enough content words with it (or claims "must" where the source says "may", or a restriction where the quote states none) is dropped and counted. For a `not_allowed` item the check uses the banned action and its alternative together. When a cited document has been amended and the amending text covers the same point, the citation moves to the amending document and the answer says which document it relied on (`relies_on`).

Resilience (`resilience.py`): one rate limiter per model, shared by every step that can call it, so a model's requests and tokens per minute hold across the whole pipeline. Retries with exponential backoff and jitter (5 tries), fallback to the next model on errors, timeouts or an unusable reply, and cost reservation under a lock so parallel requests cannot overspend.

## Quick start

### Local (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
Copy-Item .env.example .env

# Models (Ollama from https://ollama.com)
ollama pull qwen2.5:7b
ollama pull llama3.2:3b

# Build page records, then start the API on http://127.0.0.1:8000
python -m compliance_planner.ingest
python -m compliance_planner.api
```

Open `http://127.0.0.1:8000/docs` for the interactive API page.

### Docker

Ollama runs on the host. The container reaches it at `host.docker.internal`.

```powershell
docker compose up -d --build
Invoke-RestMethod http://127.0.0.1:8000/healthz
docker compose down
```

The image builds `pages.jsonl` from the committed source documents during the build. To run Ollama in a container instead, see the `ollama` profile in `docker-compose.yml`.

## Configuration

### Models: `config/models.yaml`

Each entry has an `id`, the API style (`openai` for any OpenAI-compatible server, `anthropic` for the Messages API), `base_url`, the name of the environment variable holding the key (`api_key_env`), the provider's model name, prices per million tokens, rate limits and a timeout. `${NAME:-default}` placeholders are filled from the environment. Adding or swapping a model is a config change only.

Two optional fields exist for thinking models, which count their reasoning against `max_tokens` and otherwise return empty or cut-off JSON:

```yaml
  - id: gemini-lite
    api: openai
    base_url: https://generativelanguage.googleapis.com/v1beta/openai
    api_key_env: GEMINI_API_KEY
    model: gemini-3.5-flash-lite
    price_per_million_tokens: {input: 0.30, output: 2.50}
    limits: {requests_per_minute: 12, tokens_per_minute: 200000}
    timeout_s: 120
    min_output_tokens: 8192              # raise the token budget sent to the API
    extra_body: {reasoning_effort: low}  # extra fields added to the request body
```

Two more optional fields cover models that reject request parameters older models accept. By default every request sends `temperature: 0` and `max_tokens`.

- `temperature: null` leaves temperature out of the request. Newer Claude models reject a fixed temperature.
- `max_tokens_field: max_completion_tokens` sends the token limit under that name. OpenAI reasoning models reject `max_tokens`. This applies to `api: openai` entries; the Anthropic Messages API always takes `max_tokens`.

```yaml
  - id: claude-new
    api: anthropic
    base_url: https://api.anthropic.com/v1
    api_key_env: ANTHROPIC_API_KEY
    model: <claude model name>
    price_per_million_tokens: {input: 3.00, output: 15.00}
    limits: {requests_per_minute: 50, tokens_per_minute: 40000}
    temperature: null                    # do not send temperature

  - id: openai-reasoning
    api: openai
    base_url: https://api.openai.com/v1
    api_key_env: OPENAI_API_KEY
    model: <reasoning model name>
    price_per_million_tokens: {input: 1.10, output: 4.40}
    limits: {requests_per_minute: 50, tokens_per_minute: 200000}
    temperature: null                    # reasoning models also reject a fixed temperature
    max_tokens_field: max_completion_tokens
    min_output_tokens: 8192              # reasoning tokens count against the limit
```

The configured models are two local models through Ollama (`local-medium` = qwen2.5:7b, `local-small` = llama3.2:3b) and Gemini 3.5 Flash Lite on the free tier. **Prices are assumed.** Real spend was $0 (local models and a free tier). The prices let configurations be compared on cost and let the cost caps be exercised.

### Compliance checklist: `config/checklist.yaml`

Points a correct answer must cover whenever a scenario raises them: login security (2FA/OAuth), the orders-per-second threshold, empanelment of algo providers, and the broker as principal with the vendor as its agent. After drafting, the planner checks each item. If the scenario matches the item's trigger words and the answer does not cover it, the planner searches the in-force documents (never the non-binding FAQ) and adds the closest sentence as a plan step, quoted verbatim with its citation. This uses no model call, so it cannot invent a rule. It exists because small draft models left out these points even when the page was in front of them. Items are config only: add or remove them without code changes.

### Model per step: `config/selected.yaml`

Written by `optimize`. Each pipeline step (`query`, `draft`) uses its selected model first, then the other models as fallback. Without this file, models are tried in the order of `models.yaml`.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_KEY` | `ollama` | API key for the local models (Ollama ignores it) |
| `GEMINI_API_KEY` | unset | Key for `gemini-lite`; any model's key is read from its `api_key_env` |
| `PLANNER_BUDGET_USD` | `5.00` | Total spend cap for the process. Requests that would exceed it fail with `budget_exceeded` |
| `PLANNER_MAX_REQUEST_USD` | `0.05` | Cap for one API request across all of its model calls (`request_cap_exceeded`) |
| `PLANNER_REQUEST_TIMEOUT_S` | `600` | Time limit for one plan request (`timeout`) |
| `PLANNER_MAX_CONCURRENCY` | `2` | Plans running at once; further requests wait in a queue (waiting counts toward the timeout) |
| `PLANNER_TOP_K` | `12` | Pages sent to the draft model |
| `OLLAMA_URL` | `http://localhost:11434` | Model server for the local models. Docker sets it to the host |
| `PLANNER_DEBUG` | unset | `1` prints raw model output and the reason for each dropped, repaired or relinked citation |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Address the API listens on (Docker uses `0.0.0.0`) |

Copy `.env.example` to `.env` to change these. `.env` is git-ignored and never committed.

## API

`POST /v1/plan`

```json
{"scenario": "A broker wants to let its retail clients run their own Python strategies through its trading API.",
 "max_cost_usd": 0.01}
```

`scenario` is required (10 to 4000 characters). `max_cost_usd` is optional and can only lower the server's per-request cap.

Errors always have the shape `{"error": {"type": "...", "message": "..."}}`:

| HTTP | `type` | When |
|---|---|---|
| 422 | `invalid_request` | Body missing or invalid |
| 402 | `request_cap_exceeded` | This request could cost more than its cap |
| 402 | `budget_exceeded` | The total budget would be exceeded |
| 429 | `rate_limited` | Every model was rate limited |
| 504 | `timeout` | A model or the whole plan ran out of time |
| 502 | `upstream_error` | Every model failed for another reason |
| 502 | `planning_error` | Model output unusable after a retry, or no passages found |
| 404 | `not_found` | Unknown path |
| 500 | `internal_error` | Unexpected error (details are logged, not returned) |

`GET /healthz` returns status, spend so far and the caps.

## Python client

```powershell
python -m pip install ./client
```

```python
from compliance_planner_client import PlannerClient, AsyncPlannerClient, BudgetExceededError

with PlannerClient("http://127.0.0.1:8000") as client:
    result = client.plan("A broker wants to let its retail clients run their own Python strategies.")
    for step in result.plan:
        print(step.step, step.citations[0].document, step.citations[0].page)

async with AsyncPlannerClient("http://127.0.0.1:8000") as client:
    result = await client.plan("...", max_cost_usd=0.01)
```

Responses are typed pydantic models. Every server error type maps to an exception (`InvalidRequestError`, `BudgetExceededError`, `RequestCapExceededError`, `RateLimitedError`, `UpstreamError`, `PlanningFailedError`, `PlannerTimeoutError`, `ServerError` and others), all subclasses of `PlannerError`. Rate limits, upstream errors, 503 and connection failures are retried with exponential backoff, or after the server's `Retry-After`. Timeouts are not retried, because a plan can take minutes.

## Evaluation

```powershell
python -m compliance_planner.evaluate --check                        # validate expected citations against the pages
python -m compliance_planner.evaluate --answers reports/answers      # run all scenarios, save every full answer
python -m compliance_planner.evaluate --ids s01,s09                  # run a subset
```

`eval/scenarios.jsonl` has 23 scenarios: 8 allowed, 6 not allowed, 4 unsettled and 5 amended or replaced. Each row has the expected category, the key points a correct answer must contain, and the exact citations it must contain (document, page and quote; where the same rule appears word for word in several documents, any of them counts). `--check` confirms every expected quote is really on its page, so the expectations come from the documents themselves.

Metrics, per scenario s:

- **Category correct** c(s): not allowed means at least one `not_allowed` item; unsettled means an open question and no restriction; allowed means at least one plan step; amended means citing the current document and never the replaced one. **Accuracy** is the mean of c.
- **Citation recall** r(s): share of the expected citations the answer cites (same document and page).
- **Key point recall** k(s): share of key points whose phrases appear in the answer.
- **Quality** q(s): mean of c, r and k. A failed request scores 0.
- **Hallucination rate**: claims dropped because no citation backs them (the quote is not on the page, or it does not say what is claimed), divided by all claims the model made. Dropped claims never reach the user, so this measures how often the model invents, not what the user sees. **Unsupported claim rate** counts only the second kind, and **quote failure rate** is failed quotes over quotes checked.
- **Cost per answer**, and **p50/p95 latency** (nearest rank).

Results go to `reports/eval.csv` (per scenario) and `reports/eval_summary.json`.

## Example answers

`examples/README.md` has the three example scenarios from the assignment answered by the selected models, with every citation (document, page, quote), and `examples/example_N.json` has the exact API responses. Regenerate with `python scripts/run_examples.py`.

## Model selection (optimize)

```powershell
python -m compliance_planner.optimize --eval eval/scenarios.jsonl --min-quality 0.8 --budget-usd 5
```

Greedy upgrade search instead of every combination:

1. **Screen** on a fixed subset of 8 scenarios (2 per category, chosen to include the hard ones).
2. Start with the cheapest model for every step. If the setup misses the bar, try each one-step upgrade (one step moves to the next more expensive model) and keep going from the best.
3. **Confirm** the best screened setups on all 23 scenarios. Pick the cheapest one that meets `--min-quality` on the full set. If none does, keep the best and record `meets_min_quality: false`.

With 3 models and 2 steps this ran 8 screening runs and 2 full runs instead of 9 full runs. Every run shares one budget (`--budget-usd`) and the per-request cap; the search stops cleanly when the budget would be crossed. `--strategy grid` runs every combination on the full set, for comparison. `--resume` reuses runs already in the report.

Outputs: `reports/optimize.csv` (quality, accuracy, hallucination rate, citation recall, cost per answer, p50 and p95 latency per run, screen and full), `reports/optimize_runs/` (per-scenario detail) and `config/selected.yaml`.

## Parallel load test

With the API running:

```powershell
python scripts/load_test.py --n 25
```

Sends 25 requests at once through the async client. It reports status and latency per request, and checks that the server's spend rose by exactly the sum of the per-request costs. Results: `reports/load_test.csv`.

## Tests

```powershell
python -m pytest -q                 # server: 121 tests (planner, verifier, retrieval, resilience, API, eval, optimize)
python -m pytest -q client/tests    # client package
```

No test calls a real model. Model calls are faked, and HTTP is mocked. `tests/test_anthropic_pipeline.py` runs the full pipeline (query and draft) through the Anthropic adapter, and `tests/test_shared_limits.py` checks that one model's rate limit holds across both steps.

## Results

### Model search (`reports/optimize.csv`)

| Query model | Draft model | Stage | Quality | Accuracy | Halluc. rate | Citation recall | Cost per answer | p50 | p95 |
|---|---|---|---|---|---|---|---|---|---|
| 3B | 3B | screen | 0.597 | 0.625 | 0.08 | 0.38 | $0.00026 | 112 s | 160 s |
| 7B | 3B | screen | 0.639 | 0.750 | 0.12 | 0.50 | $0.00031 | 147 s | 384 s |
| 3B | 7B | screen | 0.681 | 0.750 | 0.00 | 0.50 | $0.00081 | 169 s | 257 s |
| 7B | 7B | screen | 0.639 | 0.750 | 0.48 | 0.50 | $0.00083 | 175 s | 319 s |
| 3B | Gemini | screen | 0.583 | 0.500 | 0.00 | 0.50 | $0.00184 | 15 s | 34 s |
| Gemini | 7B | screen | 0.597 | 0.625 | 0.06 | 0.50 | $0.00097 | 149 s | 232 s |
| 7B | Gemini | screen | **0.806** | 0.750 | 0.00 | 0.75 | $0.00202 | 9 s | 21 s |
| Gemini | Gemini | screen | 0.736 | 0.750 | 0.00 | 0.63 | $0.00206 | 4 s | 43 s |
| 3B | 7B | full (23) | 0.647 | 0.783 | 0.07 | 0.55 | $0.00081 | 374 s | 606 s |
| 7B | Gemini | full (23) | 0.7995 | 0.826 | 0.00 | 0.64 | $0.00163 | 8 s | 11 s |
| **7B** | **Gemini** | **full (23), after fixes** | **0.8292** | **0.826** | **0.00** | **0.70** | **$0.00182** | **6 s** | **9 s** |

Selected: 7B (local) for the query step and Gemini 3.5 Flash Lite for the draft. Before the review fixes it scored 0.7995, just under the bar. After them, the same pair scores **0.8292** on all 23 scenarios (`reports/eval_v14.csv`), so `config/selected.yaml` records `meets_min_quality: true`. Hallucination rate stays 0. The best local-only setup costs half as much per answer (assumed prices) but scores 0.647.

What the review fixes changed:

- **Exception guard.** A cited general rule followed within three sentences by "However", "Provided that", "Except" or "Notwithstanding" gets that sentence added to the step, with its own citation. Example 1 used to say every strategy must run on the broker's servers; it now says tech-savvy clients host their algo at their own end (doc 12).
- **Plan follow-up.** If the plan is empty while `not_allowed` has items, the planner asks once more for the steps that reach the allowed alternative. Example 3's plan was empty.
- **Claim rescue.** s12 (password-only login) dropped its only claim because the model cited an audit checklist question. A claim whose citations fail is now kept if another sent page has a sentence that backs it (here doc 05 p11, two factor authentication). It still counts as unsupported in the metrics.
- **Scope prompt.** The query prompt now lists login security among the topics the documents cover; s12 had been judged out of scope.
- **Compliance checklist** (`config/checklist.yaml`), described under Configuration.

Remaining misses: s13 (must a broker run mock sessions?) is unsettled in the documents but the model answers it as settled; s18 and s19 need a corrigendum's wording. Scores of single scenarios move by up to 0.3 between runs (the run before the checklist was added scored 0.8444, the final one 0.8292), so differences under about 0.03 in quality are noise.

### 25 parallel requests (`scripts/load_test.py`, `reports/load_test.csv`)

| | Local models, no concurrency bound | Local models, `PLANNER_MAX_CONCURRENCY=2` | Selected setup (7B query, Gemini draft) |
|---|---|---|---|
| Succeeded | 16 of 25 | 25 of 25 | **25 of 25** |
| Errors | 8 timeouts (504), 1 planning error | none | none |
| Wall clock | 600 s (cut off) | 434 s | 164 s |
| p50 / p95 latency | 150 s / 542 s | 227 s / 418 s | 100 s / 157 s |
| Ledger check (sum of request costs vs server spend) | $0.004265 vs $0.005096 | equal | $0.041273 vs $0.041273 |

Without a bound, all 25 requests reached Ollama at once, model calls hit their timeout, and retries plus fallback to the slower model added more load. With at most 2 plans running, every request succeeds and spend matches exactly. With Gemini drafting, its 12 requests per minute limit holds across both steps because the limiter is shared per model.

### What broke with a hosted model, and the fixes

- **Thinking tokens.** Gemini 3 counts its reasoning against `max_tokens`. With 200 tokens for the query step it returned a cut-off fragment, and the 2000-token draft stopped mid-JSON, so every draft silently fell back to the slow local model. Fix: `min_output_tokens` and `extra_body: {reasoning_effort: low}` per model.
- **Free-tier quota.** Gemini 3.8 Flash allows 20 requests a day; the eval hit 429 after 20. Switched to 3.5 Flash Lite (500 a day, 15 a minute) by changing two lines of `models.yaml`.
- **Network drops.** Overnight, short connection losses failed whole screening runs. Retries now wait up to about 30 s (5 tries, backoff from 2 s).

## Known limits

- **Word overlap is a weak test of support.** The verifier's support check compares content words, so a correct claim worded differently from its source can be dropped (this caused the s12 failure described in the write-up), and a loosely related sentence can be attached as extra evidence.
- **Keyword retrieval.** BM25 matches words, not meaning. Short amending documents rank low, which is why they are now searched on every question.
- **Open questions.** The smaller draft models rarely write open questions, so unsettled scenarios score lower than the rest.
- **Data issues.** FAQ 9 (non-binding) conflicts with doc 05 para 12.1 on mock trading. Doc 14 is consolidated as of 10 Oct 2026 but includes a 9 Nov 2026 amendment. Doc 16's issue date comes from its file name; pages 123 and 151 look scanned and are skipped.
- **Cost.** Prices are assumed. Failed model calls are counted as $0.

## Layout

```
config/          models.yaml, selected.yaml, doc_register.yaml, prompts/
data/raw/        the 16 given documents (14 PDF, 2 Word)
src/compliance_planner/
  ingest.py      PDF and Word pages to JSONL      register.py   document register
  retrieval.py   BM25 search, amendment links     llm/          OpenAI-compatible and Anthropic clients
  resilience.py  retries, shared rate limits, fallback, cost caps
  planner.py     scope check, queries, retrieval, drafting, verification
  api.py         FastAPI app                      evaluate.py   eval runner and scorer
  optimize.py    greedy model search per step
client/          installable Python client with its own tests
eval/            scenarios.jsonl
examples/        answers to the three assignment scenarios
scripts/         load_test.py, run_examples.py
tests/           server tests
```
