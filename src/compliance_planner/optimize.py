from __future__ import annotations

import argparse
import asyncio
import csv
import itertools
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from compliance_planner.evaluate import DEFAULT_EVAL, load_scenarios, run_eval, summarize, write_csv

STEPS = ("query", "draft")
SELECTED_PATH = Path("config/selected.yaml")
REPORT_PATH = Path("reports/optimize.csv")
COLUMNS = [
    "query_model", "draft_model", "stage", "quality", "accuracy", "hallucination_rate", "unsupported_claim_rate",
    "quote_failure_rate", "citation_recall", "key_point_recall", "cost_per_answer_usd", "total_cost_usd",
    "latency_p50_s", "latency_p95_s", "scenarios", "errors", "budget_stopped", "minutes",
    "meets_min_quality", "selected",
]


def combinations(model_ids: list[str]) -> list[dict[str, str]]:
    """Every assignment of a model to each step."""
    return [dict(zip(STEPS, combo)) for combo in itertools.product(model_ids, repeat=len(STEPS))]


def route_order(model_ids: list[str], preferred: str | None) -> list[str]:
    """Preferred model first, the rest after it as fallback."""
    if preferred in model_ids:
        return [preferred] + [m for m in model_ids if m != preferred]
    return list(model_ids)


def choose(results: list[dict], min_quality: float) -> tuple[dict, bool]:
    """Cheapest combination that reaches min_quality (ties: lower p95, then higher quality).
    If none reaches it, the highest-quality combination, flagged as not meeting the bar."""
    passing = [r for r in results if r["quality"] >= min_quality and not r["budget_stopped"]]
    if passing:
        best = min(passing, key=lambda r: (r["cost_per_answer_usd"], r["latency_p95_s"], -r["quality"]))
        return best, True
    best = max(results, key=lambda r: (r["quality"], -r["cost_per_answer_usd"], -r["latency_p95_s"]))
    return best, False


def load_selection(path: Path | str = SELECTED_PATH) -> dict[str, str] | None:
    path = Path(path)
    if not path.exists():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    selected = data.get("selected") or {}
    found = {step: str(selected[step]) for step in STEPS if selected.get(step)}
    return found or None


def write_selection(path: Path, best: dict, meets: bool, min_quality: float, eval_path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "selected": {"query": best["query_model"], "draft": best["draft_model"]},
        "meets_min_quality": meets,
        "min_quality": min_quality,
        "metrics": {k: best[k] for k in COLUMNS if k in best and k not in ("query_model", "draft_model", "selected")},
        "eval": str(eval_path),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def write_report(results: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)


def read_report(path: Path) -> list[dict]:
    if not path.exists():
        return []
    numeric = {"quality", "accuracy", "hallucination_rate", "unsupported_claim_rate", "quote_failure_rate",
               "citation_recall", "key_point_recall", "cost_per_answer_usd", "total_cost_usd", "latency_p50_s",
               "latency_p95_s", "minutes"}
    rows = []
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            for key in numeric:
                row[key] = float(row[key]) if row.get(key) not in (None, "") else None
            row["scenarios"] = int(row["scenarios"])
            row["errors"] = int(row["errors"])
            row["budget_stopped"] = row["budget_stopped"] == "True"
            rows.append(row)
    return rows


class ScopedPlanner:
    """Runs each plan under the per-request cap, as the API does."""

    def __init__(self, inner, cap_usd: float) -> None:
        self.inner = inner
        self.cap_usd = cap_usd

    async def plan(self, scenario: str):
        from compliance_planner.resilience import request_scope

        with request_scope(self.cap_usd):
            return await self.inner.plan(scenario)


def screening_set(scenarios: list[dict], per_category: int) -> list[dict]:
    """A small stratified subset: the first `per_category` scenarios of each category."""
    picked, counts = [], {}
    for s in scenarios:
        if counts.get(s["category"], 0) < per_category:
            picked.append(s)
            counts[s["category"]] = counts.get(s["category"], 0) + 1
    return picked


def upgrades(combo: dict[str, str], order: list[str]) -> list[dict[str, str]]:
    """Neighbours of a combination: one step moved to the next more expensive model."""
    out = []
    for step in STEPS:
        i = order.index(combo[step])
        if i + 1 < len(order):
            out.append({**combo, step: order[i + 1]})
    return out


async def greedy_search(evaluate, scenarios: list[dict], subset: list[dict], order: list[str],
                        min_quality: float) -> None:
    """Greedy upgrade search. Start with the cheapest model for every step and screen it on a small
    stratified subset. While below the bar, try each one-step upgrade (one step moved to the next more
    expensive model) on the subset and keep the best. A combination that clears the bar on the subset
    is confirmed on the full set. If nothing is confirmed, the best screened combination gets one full run.
    `evaluate(combo, scenarios, stage)` runs the eval (or returns its cached summary row)."""
    current = {step: order[0] for step in STEPS}
    screened: list[tuple[dict, dict]] = []
    while True:
        row = await evaluate(current, subset, "screen")
        screened.append((row, current))
        if row["budget_stopped"]:
            return
        if row["quality"] >= min_quality:
            full = await evaluate(current, scenarios, "full")
            if full["quality"] >= min_quality or full["budget_stopped"]:
                return
        options = upgrades(current, order)
        if not options:
            break
        scored = []
        for combo in options:
            r = await evaluate(combo, subset, "screen")
            screened.append((r, combo))
            if r["budget_stopped"]:
                return
            scored.append((r, combo))
        current = max(scored, key=lambda rc: (rc[0]["quality"], -rc[0]["cost_per_answer_usd"]))[1]
    best_row, best_combo = max(screened, key=lambda rc: (rc[0]["quality"], -rc[0]["cost_per_answer_usd"]))
    await evaluate(best_combo, scenarios, "full")


async def optimize(args: argparse.Namespace, scenarios: list[dict]) -> int:
    from compliance_planner.config import load_models
    from compliance_planner.llm import build_client
    from compliance_planner.planner import Planner
    from compliance_planner.resilience import Caps, CostLedger, ResilientClient, load_caps
    from compliance_planner.retrieval import build_default_retriever

    models = load_models()
    model_ids = [m.strip() for m in args.models.split(",") if m.strip()] or list(models)
    unknown = [m for m in model_ids if m not in models]
    if unknown:
        print(f"unknown model ids: {unknown}; known: {list(models)}", file=sys.stderr)
        return 2
    price = lambda m: models[m].price_per_million_tokens.input + models[m].price_per_million_tokens.output
    order = sorted(model_ids, key=price)  # cheapest first

    caps = load_caps()
    ledger = CostLedger(Caps(total_usd=args.budget_usd, per_request_usd=caps.per_request_usd))
    retriever = build_default_retriever()
    results: list[dict] = read_report(args.out) if args.resume else []
    cache = {(r["query_model"], r["draft_model"], r.get("stage", "full")): r for r in results}

    async def evaluate(combo: dict[str, str], subset: list[dict], stage: str) -> dict:
        key = (combo["query"], combo["draft"], stage)
        if key in cache:
            return cache[key]
        print(f"=== [{stage}] query={key[0]} draft={key[1]} on {len(subset)} scenarios", file=sys.stderr, flush=True)
        limiters: dict = {}  # if both steps use the same model, they share its rate limit
        clients = {
            step: ResilientClient([(build_client(models[mid]), models[mid])], ledger, limiters=limiters)
            for step, mid in combo.items()
        }
        planner = ScopedPlanner(Planner(clients, retriever), caps.per_request_usd)
        start = time.perf_counter()
        rows = await run_eval(planner, subset, args.concurrency)
        write_csv(rows, args.out.parent / "optimize_runs" / f"{stage}__{key[0]}__{key[1]}.csv")
        summary = summarize(rows)
        result = {
            "query_model": key[0], "draft_model": key[1], "stage": stage,
            **{k: summary.get(k) for k in COLUMNS if k in summary},
            "budget_stopped": any(r["error"].startswith("BudgetExceeded") for r in rows),
            "minutes": round((time.perf_counter() - start) / 60, 1),
        }
        results.append(result)
        cache[key] = result
        write_report(results, args.out)  # saved after every run, so --resume can continue
        print(f"    quality={result['quality']} cost/answer=${result['cost_per_answer_usd']} "
              f"p95={result['latency_p95_s']}s minutes={result['minutes']}", file=sys.stderr, flush=True)
        return result

    if args.strategy == "grid":  # every combination on the full set (the old behaviour, for comparison)
        for combo in combinations(model_ids):
            if (await evaluate(combo, scenarios, "full"))["budget_stopped"]:
                break
    else:
        await greedy_search(evaluate, scenarios, screening_set(scenarios, args.screen_per_category),
                            order, args.min_quality)

    finals = [r for r in results if r.get("stage", "full") == "full"]
    if not finals:
        print("no full-set results", file=sys.stderr)
        return 1
    best, meets = choose(finals, args.min_quality)
    for r in results:
        r["meets_min_quality"] = r["quality"] >= args.min_quality
        r["selected"] = r is best
    write_report(results, args.out)
    write_selection(args.selected, best, meets, args.min_quality, args.eval)
    runs = len([r for r in results if r.get("stage") == "screen"])
    print(f"selected query={best['query_model']} draft={best['draft_model']} quality={best['quality']} "
          f"meets_min_quality={meets} ({runs} screening runs, {len(finals)} full runs)")
    print(f"wrote {args.out} and {args.selected}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pick a model per step under a quality bar and a budget.")
    parser.add_argument("--eval", type=Path, default=DEFAULT_EVAL)
    parser.add_argument("--min-quality", type=float, default=0.8)
    parser.add_argument("--budget-usd", type=float, default=5.0)
    parser.add_argument("--models", default="", help="comma-separated model ids (default: all)")
    parser.add_argument("--ids", default="", help="comma-separated scenario ids (default: all)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--out", type=Path, default=REPORT_PATH)
    parser.add_argument("--selected", type=Path, default=SELECTED_PATH)
    parser.add_argument("--resume", action="store_true", help="skip runs already in --out")
    parser.add_argument("--strategy", choices=["greedy", "grid"], default="greedy",
                        help="greedy: screen on a subset, upgrade one step at a time (default); grid: every combination")
    parser.add_argument("--screen-per-category", type=int, default=2,
                        help="scenarios per category in the screening subset")
    args = parser.parse_args(argv)

    from dotenv import load_dotenv

    load_dotenv()
    scenarios = load_scenarios(args.eval)
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        scenarios = [s for s in scenarios if s["id"] in wanted]
    if args.limit:
        scenarios = scenarios[: args.limit]
    return asyncio.run(optimize(args, scenarios))


if __name__ == "__main__":
    sys.exit(main())