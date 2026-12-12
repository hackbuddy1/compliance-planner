import pytest

from compliance_planner.optimize import (
    choose,
    combinations,
    load_selection,
    read_report,
    route_order,
    write_report,
    write_selection,
)


def result(q, d, quality, cost, p95=10.0, stopped=False) -> dict:
    return {"query_model": q, "draft_model": d, "quality": quality, "cost_per_answer_usd": cost,
            "latency_p95_s": p95, "budget_stopped": stopped, "scenarios": 23, "errors": 0}


def test_combinations_cover_every_step_assignment():
    combos = combinations(["m", "s"])
    assert len(combos) == 4
    assert {"query": "s", "draft": "m"} in combos


def test_choose_cheapest_that_passes():
    results = [result("m", "m", 0.9, 0.02), result("s", "m", 0.85, 0.01), result("s", "s", 0.6, 0.0)]
    best, meets = choose(results, 0.8)
    assert meets
    assert (best["query_model"], best["draft_model"]) == ("s", "m")


def test_choose_breaks_cost_ties_by_latency():
    results = [result("m", "m", 0.9, 0.0, p95=200), result("s", "m", 0.82, 0.0, p95=120)]
    best, _ = choose(results, 0.8)
    assert best["query_model"] == "s"


def test_choose_falls_back_to_best_quality_and_flags_it():
    results = [result("m", "m", 0.7, 0.0), result("s", "s", 0.5, 0.0)]
    best, meets = choose(results, 0.8)
    assert not meets
    assert best["quality"] == 0.7


def test_budget_stopped_run_cannot_be_selected_as_passing():
    results = [result("m", "m", 0.95, 0.0, stopped=True), result("s", "m", 0.81, 0.0)]
    best, meets = choose(results, 0.8)
    assert meets and best["query_model"] == "s"


def test_route_order_puts_selected_first():
    assert route_order(["a", "b", "c"], "b") == ["b", "a", "c"]
    assert route_order(["a", "b"], None) == ["a", "b"]
    assert route_order(["a", "b"], "zzz") == ["a", "b"]


def test_selection_and_report_round_trip(tmp_path):
    best = result("s", "m", 0.85, 0.0) | {"accuracy": 0.9}
    write_selection(tmp_path / "selected.yaml", best, True, 0.8, tmp_path / "eval.jsonl")
    assert load_selection(tmp_path / "selected.yaml") == {"query": "s", "draft": "m"}
    assert load_selection(tmp_path / "missing.yaml") is None

    write_report([best | {"minutes": 1.5}], tmp_path / "optimize.csv")
    rows = read_report(tmp_path / "optimize.csv")
    assert rows[0]["quality"] == pytest.approx(0.85)
    assert rows[0]["budget_stopped"] is False

# ---------- greedy search ----------

from compliance_planner.optimize import greedy_search, screening_set, upgrades  # noqa: E402

ORDER = ["small", "medium", "large"]  # cheapest first


def fake_evaluator(quality: dict, cost: dict | None = None):
    """quality[(query, draft, stage)] -> score. Records every run."""
    calls = []

    async def evaluate(combo, subset, stage):
        key = (combo["query"], combo["draft"], stage)
        calls.append(key)
        return {"quality": quality.get(key, quality.get((combo["query"], combo["draft"]), 0.0)),
                "cost_per_answer_usd": (cost or {}).get(combo["draft"], 0.0), "budget_stopped": False}

    return evaluate, calls


def test_upgrades_move_one_step_to_the_next_model():
    assert upgrades({"query": "small", "draft": "small"}, ORDER) == [
        {"query": "medium", "draft": "small"}, {"query": "small", "draft": "medium"}]
    assert upgrades({"query": "large", "draft": "large"}, ORDER) == []


def test_screening_set_is_stratified():
    rows = [{"id": f"s{i}", "category": c} for i, c in enumerate("aaabbbcc")]
    assert [r["id"] for r in screening_set(rows, 2)] == ["s0", "s1", "s3", "s4", "s6", "s7"]


async def test_greedy_stops_at_first_combination_that_passes_without_running_every_one():
    quality = {("small", "small"): 0.5, ("medium", "small"): 0.6, ("small", "medium"): 0.85}
    evaluate, calls = fake_evaluator(quality)
    await greedy_search(evaluate, ["full set"], ["subset"], ORDER, 0.8)
    full_runs = [c for c in calls if c[2] == "full"]
    assert full_runs == [("small", "medium", "full")]       # only the winner runs on the full set
    assert len({c[:2] for c in calls}) == 3                  # 3 of the 9 combinations ever touched


async def test_greedy_runs_best_screened_combination_fully_when_bar_is_never_met():
    quality = {("small", "small"): 0.3, ("medium", "small"): 0.4, ("small", "medium"): 0.5,
               ("medium", "medium"): 0.55, ("large", "medium"): 0.6, ("medium", "large"): 0.7,
               ("large", "large"): 0.65}
    evaluate, calls = fake_evaluator(quality)
    await greedy_search(evaluate, ["full set"], ["subset"], ORDER, 0.8)
    assert [c for c in calls if c[2] == "full"] == [("medium", "large", "full")]
