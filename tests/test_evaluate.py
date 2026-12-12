import asyncio
from collections import Counter

import pytest

from compliance_planner.evaluate import (
    category_correct,
    check_anchors,
    load_scenarios,
    percentile,
    run_eval,
    score_one,
    summarize,
)
from compliance_planner.planner import match_key
from compliance_planner.schemas import (
    Citation,
    NotAllowed,
    OpenQuestion,
    PlanResponse,
    PlanStep,
    Usage,
    Verification,
)

NEW = "08_NSE_2025-09-19_Corrigendum"
OLD = "10_NSE_2025-04-29_Trading-Software-Circular"


def response(plan=(), not_allowed=(), questions=(), checked=0, failed=0) -> dict:
    return {
        "plan": [{"step": s, "why": "", "citations": [{"document": f"{d}.pdf", "page": 1, "quote": q}]}
                 for s, d, q in plan],
        "not_allowed": [{"what": w, "alternative": "", "citations": [{"document": f"{d}.pdf", "page": 1, "quote": ""}]}
                        for w, d in not_allowed],
        "open_questions": [{"question": q, "why_unclear": ""} for q in questions],
        "usage": {"cost_usd": 0.01},
        "verification": {"claims": 2, "dropped_claims": 0, "citations_checked": checked, "citations_failed": failed},
    }


def scenario(category="allowed", expected=(NEW,), avoid=(), points=()) -> dict:
    return {"id": "t1", "scenario": "x", "category": category, "expected_docs": list(expected),
            "avoid_docs": list(avoid), "key_points": [{"label": p, "any": [p]} for p in points], "anchors": []}


def test_scenario_file_meets_assignment_minimums():
    rows = load_scenarios("eval/scenarios.jsonl")
    counts = Counter(r["category"] for r in rows)
    assert len(rows) >= 20
    assert counts["not_allowed"] >= 3
    assert counts["unsettled"] >= 3
    assert counts["amended"] >= 2


def test_score_counts_key_points_and_citations():
    s = scenario(points=("static ip", "oauth")) | {"expected_citations": [
        {"label": "static ip rule", "any": [{"doc": NEW, "page": 1, "quote": "static IP"}]},
        {"label": "2fa rule", "any": [{"doc": NEW, "page": 9, "quote": "2FA"}]},
    ]}
    r = response(plan=[("Use a static IP", NEW, "access only through static IP")])
    row = score_one(s, r, 1.5)
    assert row["category_ok"] == 1.0
    assert row["doc_hit"] == 1.0
    assert row["key_recall"] == 0.5
    assert row["citation_recall"] == 0.5  # cites page 1, not page 9
    assert row["quality"] == pytest.approx((1 + 0.5 + 0.5) / 3, abs=1e-4)


def test_amended_fails_when_replaced_document_is_cited():
    s = scenario(category="amended", expected=(NEW,), avoid=(OLD,))
    assert category_correct(s, response(plan=[("a", NEW, "q")]))
    assert not category_correct(s, response(plan=[("a", NEW, "q"), ("b", OLD, "q")]))


def test_unsettled_needs_question_and_no_restriction():
    s = scenario(category="unsettled", expected=())
    assert category_correct(s, response(questions=["unclear?"]))
    assert not category_correct(s, response(questions=["unclear?"], not_allowed=[("x", NEW)]))


def test_failed_request_scores_zero():
    row = score_one(scenario(), None, 2.0, "PlanningError: bad")
    assert row["quality"] == 0.0 and row["error"]


def test_percentile_nearest_rank():
    values = [float(v) for v in range(1, 21)]
    assert percentile(values, 50) == 10.0
    assert percentile(values, 95) == 19.0
    assert percentile([], 50) == 0.0


def test_summary_hallucination_rate_and_cost():
    s = scenario()
    rows = [
        score_one(s, response(plan=[("a", NEW, "q")], checked=4, failed=1), 1.0),
        score_one(s, response(plan=[("a", NEW, "q")], checked=4, failed=1), 3.0),
        score_one(s, None, 9.0, "boom"),
    ]
    summary = summarize(rows)
    assert summary["quote_failure_rate"] == 0.25  # failed citations / citations checked
    assert summary["errors"] == 1
    assert summary["cost_per_answer_usd"] == pytest.approx(0.01)
    assert summary["latency_p95_s"] == 3.0  # failed requests are left out of latency


def test_check_anchors_reports_missing_terms():
    pages = {NEW: [(1, match_key("Algo providers shall not interface with the Exchange."))]}
    good = scenario() | {"anchors": [{"doc": NEW, "all": ["algo providers", "exchange"]}]}
    bad = scenario() | {"anchors": [{"doc": NEW, "all": ["static ip"]}]}
    assert check_anchors([good], pages) == []
    assert "static ip" in check_anchors([bad], pages)[0]


class FakePlanner:
    async def plan(self, text: str) -> PlanResponse:
        if text == "fail":
            raise RuntimeError("model down")
        await asyncio.sleep(0)
        return PlanResponse(
            plan=[PlanStep(step="Use static IP", why="", citations=[Citation(document=f"{NEW}.pdf", page=1, quote="static ip only")])],
            not_allowed=[NotAllowed(what="open API", alternative="", citations=[])],
            open_questions=[OpenQuestion(question="?", why_unclear="")],
            usage=Usage(),
            verification=Verification(),
        )


async def test_run_eval_keeps_going_after_a_failure():
    good = scenario(points=("static ip",))
    bad = scenario() | {"id": "t2", "scenario": "fail"}
    rows = await run_eval(FakePlanner(), [good, bad], concurrency=2)
    assert rows[0]["key_recall"] == 1.0
    assert rows[1]["error"].startswith("RuntimeError")

async def test_run_eval_saves_full_answers(tmp_path):
    import json as _json

    good = scenario(points=("static ip",))
    await run_eval(FakePlanner(), [good], answers_dir=tmp_path / "answers")
    saved = _json.loads((tmp_path / "answers" / "t1.json").read_text(encoding="utf-8"))
    assert saved["answer"]["plan"][0]["citations"][0]["page"] == 1
    assert "quality" in saved["score"]
