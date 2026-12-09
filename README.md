# Compliance Planner

A service that turns a business scenario into a compliance plan for Indian algorithmic trading rules (SEBI and NSE). Every plan step and every restriction carries a citation (document, page, quote) that is checked mechanically against the source text before it is returned. Claims whose citations fail the check are dropped and counted.

Given a scenario, `POST /v1/plan` returns:

- `plan`: steps, each with a reason and verified citations
- `not_allowed`: restricted items, each with the nearest allowed alternative
- `open_questions`: points the documents do not settle (gaps, non-binding sources, conflicts)
- `usage`: cost, tokens, latency and the model used for each step
- `verification`: claims made, claims dropped, citations checked, failed and relinked

## How it works

1. **Ingestion** (`ingest.py`): 16 source documents (14 PDFs, 2 Word files converted to PDF) become 599 page records in `data/processed/pages.jsonl`.
2. **Document register** (`config/doc_register.yaml`): status of each document (in force, superseded, non-binding), supersession links and amendments. Superseded documents are never retrieved.
3. **Query generation**: a model writes 3 short search queries for the scenario.
4. **Retrieval** (`retrieval.py`): BM25 keyword search over in-force and non-binding pages. The scenario text itself is always one of the queries, and results are merged round-robin so every query contributes. Top 6 pages go to the draft step.
5. **Drafting**: a model writes the plan as JSON. The JSON schema is enforced by the model server (`response_format`), and the `passage` field may only be one of the IDs sent in that call (`P1` to `Pn`).
6. **Verification** (`planner.py`): each quote must appear in its passage after whitespace and case normalization, with at least 15 characters. Wrapping quote marks and a leading passage ID (`P5, `) are stripped first. A quote found verbatim in a different sent passage is relinked to that passage and counted as `citations_relinked`. Anything else fails, and a claim with no verified citation is dropped.

Resilience (`resilience.py`): per-model rate limiting (requests and tokens per minute), retries with exponential backoff and jitter for retryable errors, fallback to the next model, and cost reservation under a lock so parallel requests cannot overspend.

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

Each entry has an `id`, the API style (`openai` for any OpenAI-compatible server, including Ollama, or `anthropic`), `base_url`, the name of the environment variable holding the key (`api_key_env`), the provider's model name, prices per million tokens, rate limits and a timeout. `${NAME:-default}` placeholders are filled from the environment.

**Prices are assumed.** All models run locally, so real spend is $0. The prices in `models.yaml` (7B: $0.20, 3B: $0.06 per million tokens) approximate hosted versions of open models of similar size. They exist so that configurations can be compared on cost and so that the cost caps can be exercised.

### Model per step: `config/selected.yaml`

Written by `optimize`. Each pipeline step (`query`, `draft`) uses its selected model first, then the other models as fallback. Without this file, models are tried in the order of `models.yaml`.

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `LOCAL_KEY` | `ollama` | API key for the local models (Ollama ignores it) |
| `PLANNER_BUDGET_USD` | `5.00` | Total spend cap for the process. Requests that would exceed it fail with `budget_exceeded` |
| `PLANNER_MAX_REQUEST_USD` | `0.05` | Cap for one API request across all of its model calls (`request_cap_exceeded`) |
| `PLANNER_REQUEST_TIMEOUT_S` | `600` | Time limit for one plan request (`timeout`) |
| `OLLAMA_URL` | `http://localhost:11434` | Model server for the local models. Docker sets it to the host |
| `PLANNER_DEBUG` | unset | `1` prints raw model output and the reason for each failed or relinked citation |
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
python -m compliance_planner.evaluate --check          # validate scenario anchors against the pages
python -m compliance_planner.evaluate                  # run all scenarios
python -m compliance_planner.evaluate --ids s01,s09    # run a subset
```

`eval/scenarios.jsonl` has 23 scenarios: 8 allowed, 6 not allowed, 4 unsettled and 5 amended or replaced. Each row has the expected category, expected documents, documents that must not be cited (superseded versions), key points, and anchors: terms that must appear together on one page of the expected document. `--check` verifies every anchor, so the expectations come from the documents themselves.

Metrics, per scenario s:

- **Category correct** c(s): not allowed means at least one `not_allowed` item; unsettled means an open question and no restriction; allowed means at least one plan step; amended means citing an expected (current) document and no superseded one.
- **Doc hit** d(s): a verified citation from an expected document.
- **Key point recall** k(s): share of key points whose phrases appear in the answer.
- **Quality** q(s): mean of the applicable c, d and k. A failed request scores 0.
- **Hallucination rate**: citations that failed the check divided by citations checked. **Strict failure rate** also counts relinked citations as failures.
- **Cost per answer**, and **p50/p95 latency** (nearest rank).

Results go to `reports/eval.csv` (per scenario) and `reports/eval_summary.json`.

## Model selection (optimize)

```powershell
python -m compliance_planner.optimize --eval eval/scenarios.jsonl --min-quality 0.8 --budget-usd 5
```

Tries every model for each step (`query`, `draft`): 4 combinations with 2 models. Each combination runs the full eval with one model per step and no fallback, under one shared budget and the per-request cap. It picks the cheapest combination whose quality is at least `--min-quality` (ties: lower p95 latency, then higher quality). If none reaches the bar, it keeps the best one and records `meets_min_quality: false`.

Outputs: `reports/optimize.csv` (quality, accuracy, hallucination rate, cost per answer, p50 and p95 latency per combination), `reports/optimize_runs/` (per-scenario detail) and `config/selected.yaml`. The report is saved after every combination; `--resume` skips combinations already in it.

On a laptop CPU, one scenario takes about 30 seconds (3B draft model) to 4 minutes (7B), so the full search takes 2 to 3 hours.

## Parallel load test

With the API running:

```powershell
python scripts/load_test.py --n 25
```

Sends 25 requests at once through the async client. It reports status and latency per request, and checks that the server's spend rose by exactly the sum of the per-request costs. Results: `reports/load_test.csv`.

## Tests

```powershell
python -m pytest -q                 # server: planner, verifier, retrieval, resilience, API, eval, optimize
python -m pytest -q client/tests    # client package
```

No test calls a real model. Model calls are faked, and HTTP is mocked with respx.

## Known limits

- **The verifier checks quotes, not claims.** A real quote can support an overstated step (for example "must" where the source says "may"). Category, doc hit and key point scores catch some of this, not all.
- **Keyword retrieval.** BM25 matches words, not meaning, so "how many orders per second" can miss "threshold order per second", and "mock trading" also matches disaster-recovery pages about "live trading sessions".
- **Near-duplicate rules.** The same rule appears in docs 03, 05 and 11 with small wording changes; the model sometimes blends two versions into a quote that no page contains. The verifier rejects these.
- **Data issues.** FAQ 9 (non-binding) conflicts with doc 05 para 12.1 on mock trading. Doc 14 is consolidated as of 10 Oct 2026 but includes a 9 Nov 2026 amendment. Doc 16's issue date comes from its file name, and its text extraction mixes old and new numbering; pages 123 and 151 look scanned and are skipped.
- **Cost.** Prices are assumed (see Configuration). Failed model calls are counted as $0.
- **Speed.** A 7B model on a laptop CPU takes 1 to 4 minutes per plan, and Ollama serves requests one at a time, so 25 parallel requests mostly wait in a queue.

## Layout

```
config/          models.yaml, selected.yaml, doc_register.yaml, prompts/
data/raw/        source documents        data/converted/  PDF copies of docs 06 and 07
src/compliance_planner/
  ingest.py      PDF pages to JSONL          register.py   document register
  retrieval.py   BM25 search                 llm/          OpenAI-compatible and Anthropic clients
  resilience.py  retries, rate limits, fallback, cost caps
  planner.py     queries, retrieval, drafting, verification
  api.py         FastAPI app                 evaluate.py   eval runner and scorer
  optimize.py    model search per step
client/          installable Python client with its own tests
eval/            scenarios.jsonl            scripts/      load_test.py
tests/           server tests
```