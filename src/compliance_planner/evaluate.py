from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import sys
import time
from pathlib import Path

from compliance_planner.planner import match_key

CATEGORIES = {"allowed", "not_allowed", "unsettled", "amended"}
PAGES_PATH = Path("data/processed/pages.jsonl")
DEFAULT_EVAL = Path("eval/scenarios.jsonl")
DEFAULT_OUT = Path("reports/eval.csv")

Pages = dict[str, list[tuple[int, str]]]


# ---------- loading and checking ----------

def load_scenarios(path: Path | str) -> list[dict]:
    rows: list[dict] = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        for key in ("id", "scenario", "category"):
            if key not in row:
                raise ValueError(f"line {n}: missing '{key}'")
        if row["category"] not in CATEGORIES:
            raise ValueError(f"line {n}: unknown category '{row['category']}'")
        for key in ("expected_docs", "avoid_docs", "key_points", "anchors", "expected_citations"):
            row.setdefault(key, [])
        rows.append(row)
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario ids must be unique")
    return rows


def load_pages(path: Path | str = PAGES_PATH) -> Pages:
    pages: Pages = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            pages.setdefault(record["doc_id"], []).append((record["page"], match_key(record["text"])))
    return pages


def check_anchors(scenarios: list[dict], pages: Pages) -> list[str]:
    """Each anchor's terms must all appear on one page of its document."""
    problems: list[str] = []
    for s in scenarios:
        for doc in s["expected_docs"] + s["avoid_docs"]:
            if doc not in pages:
                problems.append(f"{s['id']}: unknown document {doc}")
        for anchor in s["anchors"]:
            doc_pages = pages.get(anchor["doc"], [])
            terms = [match_key(t) for t in anchor["all"]]
            if any(all(t in text for t in terms) for _, text in doc_pages):
                continue
            where = "; ".join(
                f"'{t}' on pages {[p for p, text in doc_pages if t in text][:8]}" for t in terms
            )
            problems.append(f"{s['id']}: no page of {anchor['doc']} has all of {anchor['all']} ({where})")
        for group in s.get("expected_citations", []):
            for alt in group["any"]:
                page_text = dict(pages.get(alt["doc"], [])).get(alt["page"])
                if page_text is None:
                    problems.append(f"{s['id']}: expected citation {alt['doc']} p{alt['page']} does not exist")
                elif match_key(alt["quote"]) not in page_text:
                    problems.append(f"{s['id']}: expected quote not on {alt['doc']} p{alt['page']}: {alt['quote'][:60]}")
    return problems


# ---------- scoring one answer ----------

def _quotes(item: dict) -> list[str]:
    return [str(c.get("quote", "")) for c in item.get("citations", [])]


def answer_text(response: dict) -> str:
    parts: list[str] = []
    for item in response.get("plan", []):
        parts += [str(item.get("step", "")), str(item.get("why", ""))] + _quotes(item)
    for item in response.get("not_allowed", []):
        parts += [str(item.get("what", "")), str(item.get("alternative", ""))] + _quotes(item)
    for item in response.get("open_questions", []):
        parts += [str(item.get("question", "")), str(item.get("why_unclear", ""))]
    return match_key(" ".join(parts))


def cited_docs(response: dict) -> set[str]:
    docs: set[str] = set()
    for section in ("plan", "not_allowed"):
        for item in response.get(section, []):
            for citation in item.get("citations", []):
                docs.add(str(citation.get("document", "")).removesuffix(".docx").removesuffix(".pdf"))  # file name -> doc id
    return docs


def cited_pages(response: dict) -> set[tuple[str, int]]:
    pages: set[tuple[str, int]] = set()
    for section in ("plan", "not_allowed"):
        for item in response.get(section, []):
            for citation in item.get("citations", []):
                doc = str(citation.get("document", "")).removesuffix(".docx").removesuffix(".pdf")
                pages.add((doc, int(citation.get("page", 0))))
    return pages


def citation_recall(scenario: dict, response: dict) -> float | None:
    """Share of the scenario's expected citations (document and page) that the answer cites.
    Each expected citation may list equivalent pages (the same rule in two documents)."""
    groups = scenario.get("expected_citations", [])
    if not groups:
        return None
    cited = cited_pages(response)
    return sum(any((alt["doc"], alt["page"]) in cited for alt in g["any"]) for g in groups) / len(groups)


def category_correct(scenario: dict, response: dict) -> bool:
    expected = scenario["category"]
    if expected == "not_allowed":
        return bool(response.get("not_allowed"))
    if expected == "unsettled":
        return bool(response.get("open_questions")) and not response.get("not_allowed")
    if expected == "allowed":
        return bool(response.get("plan"))
    docs = cited_docs(response)  # amended: cite the current version, never the replaced one
    return bool(docs & set(scenario["expected_docs"])) and not docs & set(scenario["avoid_docs"])


def score_one(scenario: dict, response: dict | None, latency_s: float, error: str = "") -> dict:
    row: dict = {"id": scenario["id"], "category": scenario["category"], "error": error,
                 "latency_s": round(latency_s, 3)}
    if response is None:
        row.update(category_ok=0.0, doc_hit=None, citation_recall=None, key_recall=None, quality=0.0,
                   cost_usd=0.0, claims=0, dropped=0, unsupported=0, checked=0, failed=0, relinked=0, cited="")
        return row
    text = answer_text(response)
    docs = cited_docs(response)
    points = scenario["key_points"]
    recall = (
        sum(any(match_key(p) in text for p in kp["any"]) for kp in points) / len(points)
        if points else None
    )
    doc_hit = (1.0 if docs & set(scenario["expected_docs"]) else 0.0) if scenario["expected_docs"] else None
    category_ok = 1.0 if category_correct(scenario, response) else 0.0
    cite_recall = citation_recall(scenario, response)
    parts = [x for x in (category_ok, cite_recall, recall) if x is not None]  # quality components
    verification = response.get("verification", {})
    usage = response.get("usage", {})
    row.update(
        category_ok=category_ok,
        doc_hit=doc_hit,
        citation_recall=None if cite_recall is None else round(cite_recall, 4),
        key_recall=None if recall is None else round(recall, 4),
        quality=round(sum(parts) / len(parts), 4),
        cost_usd=float(usage.get("cost_usd", 0.0)),
        claims=int(verification.get("claims", 0)),
        dropped=int(verification.get("dropped_claims", 0)),
        unsupported=int(verification.get("unsupported_claims", 0)),
        checked=int(verification.get("citations_checked", 0)),
        failed=int(verification.get("citations_failed", 0)),
        relinked=int(verification.get("citations_relinked", 0)),
        cited=";".join(sorted(docs)),
    )
    return row


# ---------- summary ----------

def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile: sorted value at position ceil(p/100 * n)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarize(rows: list[dict]) -> dict:
    answered = [r for r in rows if not r["error"]]
    checked = sum(r["checked"] for r in rows)
    claims = sum(r["claims"] for r in rows)
    latencies = [r["latency_s"] for r in answered]
    by_category = {}
    for category in sorted({r["category"] for r in rows}):
        group = [r["category_ok"] for r in rows if r["category"] == category]
        by_category[category] = round(sum(group) / len(group), 4)
    return {
        "scenarios": len(rows),
        "answered": len(answered),
        "errors": len(rows) - len(answered),
        "quality": round(_mean([r["quality"] for r in rows]) or 0.0, 4),
        "accuracy": round(_mean([r["category_ok"] for r in rows]) or 0.0, 4),
        "accuracy_by_category": by_category,
        "doc_hit_rate": _mean([r["doc_hit"] for r in answered if r["doc_hit"] is not None]),
        "citation_recall": _mean([r["citation_recall"] for r in answered if r["citation_recall"] is not None]),
        "key_point_recall": _mean([r["key_recall"] for r in answered if r["key_recall"] is not None]),
        # claims the system made whose citation was not found on the page or did not back the claim
        "hallucination_rate": round(sum(r["dropped"] for r in rows) / claims, 4) if claims else 0.0,
        "unsupported_claim_rate": round(sum(r["unsupported"] for r in rows) / claims, 4) if claims else 0.0,
        "quote_failure_rate": round(sum(r["failed"] for r in rows) / checked, 4) if checked else 0.0,
        "relinked_rate": round(sum(r["relinked"] for r in rows) / checked, 4) if checked else 0.0,
        "strict_failure_rate": round(sum(r["failed"] + r["relinked"] for r in rows) / checked, 4) if checked else 0.0,
        "dropped_claim_rate": round(sum(r["dropped"] for r in rows) / claims, 4) if claims else 0.0,
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
        "cost_per_answer_usd": round(sum(r["cost_usd"] for r in rows) / max(len(answered), 1), 6),
        "latency_p50_s": round(percentile(latencies, 50), 3),
        "latency_p95_s": round(percentile(latencies, 95), 3),
    }


# ---------- running ----------

async def run_eval(planner, scenarios: list[dict], concurrency: int = 1,
                   answers_dir: Path | None = None) -> list[dict]:
    semaphore = asyncio.Semaphore(concurrency)

    async def one(scenario: dict) -> dict:
        async with semaphore:
            start = time.perf_counter()
            try:
                response = await planner.plan(scenario["scenario"])
                answer = response.model_dump()
                row = score_one(scenario, answer, time.perf_counter() - start)
                if answers_dir is not None:  # the full answer, every citation included
                    answers_dir.mkdir(parents=True, exist_ok=True)
                    record = {"id": scenario["id"], "scenario": scenario["scenario"], "answer": answer,
                              "score": {k: row[k] for k in ("quality", "category_ok", "citation_recall", "key_recall")}}
                    (answers_dir / f"{scenario['id']}.json").write_text(
                        json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception as exc:  # a failed scenario scores 0 but the run continues
                row = score_one(scenario, None, time.perf_counter() - start, f"{type(exc).__name__}: {exc}")
            print(f"[{row['id']}] quality={row['quality']} latency={row['latency_s']}s {row['error']}",
                  file=sys.stderr, flush=True)
            return row

    return list(await asyncio.gather(*(one(s) for s in scenarios)))


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run and score the planner on eval scenarios.")
    parser.add_argument("--eval", type=Path, default=DEFAULT_EVAL)
    parser.add_argument("--check", action="store_true", help="only validate scenario anchors")
    parser.add_argument("--ids", default="", help="comma-separated scenario ids to run")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--answers", type=Path, default=None, help="folder to save each full answer as JSON")
    args = parser.parse_args(argv)

    scenarios = load_scenarios(args.eval)
    problems = check_anchors(scenarios, load_pages())
    for problem in problems:
        print("ANCHOR", problem)
    if args.check:
        counts = {c: sum(s["category"] == c for s in scenarios) for c in sorted(CATEGORIES)}
        print(f"{len(scenarios)} scenarios {counts}; {len(problems)} anchor problems")
        return 1 if problems else 0

    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",")}
        scenarios = [s for s in scenarios if s["id"] in wanted]
    if args.limit:
        scenarios = scenarios[: args.limit]

    from dotenv import load_dotenv

    from compliance_planner.api import build_default_planner
    from compliance_planner.resilience import CostLedger, load_caps

    load_dotenv()
    planner = build_default_planner(CostLedger(load_caps()))
    rows = asyncio.run(run_eval(planner, scenarios, args.concurrency, args.answers))
    summary = summarize(rows)
    write_csv(rows, args.out)
    summary_path = args.out.with_name(args.out.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {args.out} and {summary_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())