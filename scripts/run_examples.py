"""Run the three example scenarios from the assignment and save the full answers.

    python scripts/run_examples.py

Writes examples/example_1.json .. example_3.json (the exact /v1/plan response) and
examples/README.md (the same answers, readable). Uses the models in config/selected.yaml.
"""
import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
from compliance_planner.api import build_default_planner  # noqa: E402
from compliance_planner.resilience import CostLedger, load_caps  # noqa: E402

SCENARIOS = [
    "A stockbroker wants to let its retail clients run their own Python strategies through its trading API. What must it do?",
    "A research analyst wants to sell a strategy whose logic is hidden from subscribers and that places orders for them automatically, through several brokers. How can this be done compliantly?",
    "A fintech app with no SEBI registration wants to place orders for its users through a broker's API using one shared API key. Is this possible, and if not, what is the nearest compliant setup?",
]
OUT = Path("examples")


def cites(items: list[dict]) -> str:
    return "; ".join(f'{c["document"]} p.{c["page"]}: "{c["quote"]}"' for c in items)


def to_markdown(n: int, scenario: str, answer: dict) -> str:
    lines = [f"## Example {n}", "", f"**Scenario:** {scenario}", ""]
    lines.append("**Plan**")
    lines += [f"- {s['step']}" + (f" (relies on: {s['relies_on']})" if s.get("relies_on") else "")
              + f"\n  - Why: {s['why']}\n  - Citations: {cites(s['citations'])}" for s in answer["plan"]] or ["- (none)"]
    lines += ["", "**Not allowed**"]
    lines += [f"- {x['what']}\n  - Alternative: {x['alternative']}\n  - Citations: {cites(x['citations'])}"
              for x in answer["not_allowed"]] or ["- (none)"]
    lines += ["", "**Open questions**"]
    lines += [f"- {q['question']}\n  - Why unclear: {q['why_unclear']}" for q in answer["open_questions"]] or ["- (none)"]
    u = answer["usage"]
    models = ", ".join(f"{m['step']}={m['model']}" for m in u["models"])
    lines += ["", f"Usage: cost ${u['cost_usd']:.6f}, {u['input_tokens']} input / {u['output_tokens']} output tokens, "
              f"{u['latency_ms'] / 1000:.1f} s, models: {models}", ""]
    return "\n".join(lines)


async def main() -> None:
    OUT.mkdir(exist_ok=True)
    planner = build_default_planner(CostLedger(load_caps()))
    parts = ["# Example answers", "",
             "The three example scenarios from the assignment, answered by the service with the models in "
             "config/selected.yaml. Every citation passed the verifier (the quote is on that page of that document). "
             "Regenerate with `python scripts/run_examples.py`.", ""]
    for n, scenario in enumerate(SCENARIOS, 1):
        answer = (await planner.plan(scenario)).model_dump()
        (OUT / f"example_{n}.json").write_text(json.dumps({"scenario": scenario, **answer}, indent=2), encoding="utf-8")
        parts.append(to_markdown(n, scenario, answer))
        print(f"example {n}: {len(answer['plan'])} plan steps, {len(answer['not_allowed'])} not allowed, "
              f"{len(answer['open_questions'])} open questions")
    (OUT / "README.md").write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
