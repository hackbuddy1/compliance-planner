"""Send N plan requests at the same time to a running server and report what happened.

Usage: python scripts/load_test.py --n 25 [--url http://127.0.0.1:8000]
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import time
from collections import Counter
from pathlib import Path

from compliance_planner_client import AsyncPlannerClient, PlannerError


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(1, math.ceil(p / 100 * len(ordered))) - 1]


async def run(args: argparse.Namespace) -> dict:
    lines = Path(args.eval).read_text(encoding="utf-8").splitlines()
    scenarios = [json.loads(line)["scenario"] for line in lines if line.strip()]
    picks = [scenarios[i % len(scenarios)] for i in range(args.n)]

    async with AsyncPlannerClient(args.url, timeout_s=args.timeout, max_retries=args.retries) as client:
        before = await client.health()

        async def one(index: int, scenario: str) -> dict:
            start = time.perf_counter()
            try:
                result = await client.plan(scenario)
                return {"request": index, "status": "ok", "error_type": "", "steps": len(result.plan),
                        "cost_usd": result.usage.cost_usd, "latency_s": round(time.perf_counter() - start, 1)}
            except PlannerError as exc:
                return {"request": index, "status": "error", "error_type": type(exc).__name__, "steps": 0,
                        "cost_usd": 0.0, "latency_s": round(time.perf_counter() - start, 1)}

        start = time.perf_counter()
        rows = await asyncio.gather(*(one(i, s) for i, s in enumerate(picks)))
        wall_s = time.perf_counter() - start
        after = await client.health()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    ok = [r for r in rows if r["status"] == "ok"]
    cost_sum = sum(r["cost_usd"] for r in rows)
    spent_delta = after["spent_usd"] - before["spent_usd"]
    return {
        "requests": len(rows),
        "ok": len(ok),
        "errors": dict(Counter(r["error_type"] for r in rows if r["status"] == "error")),
        "wall_clock_s": round(wall_s, 1),
        "latency_p50_s": percentile([r["latency_s"] for r in ok], 50),
        "latency_p95_s": percentile([r["latency_s"] for r in ok], 95),
        "sum_of_request_costs_usd": round(cost_sum, 6),
        "server_spent_delta_usd": round(spent_delta, 6),
        "ledger_consistent": abs(cost_sum - spent_delta) < 1e-6,
        "csv": str(out),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Parallel load test for /v1/plan.")
    parser.add_argument("--n", type=int, default=25)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--eval", default="eval/scenarios.jsonl")
    parser.add_argument("--timeout", type=float, default=3600.0, help="client timeout per request, seconds")
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--out", default="reports/load_test.csv")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args)), indent=2))


if __name__ == "__main__":
    main()