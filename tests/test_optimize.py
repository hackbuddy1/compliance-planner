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