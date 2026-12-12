from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path

from compliance_planner.llm.base import LLMClient, LLMResponse
from compliance_planner.retrieval import Passage, Retriever
from compliance_planner.schemas import (
    Citation,
    ModelUse,
    NotAllowed,
    OpenQuestion,
    PlanResponse,
    PlanStep,
    Usage,
    Verification,
)
from compliance_planner.text import normalize_text

PROMPT_DIR = Path("config/prompts")
TOP_K = 6
MAX_AMENDMENT_PAGES = 2  # pages from amending documents added to the TOP_K set
PASSAGE_CHARS = 2500      # characters of each passage shown to the model
MIN_QUOTE_CHARS = 15
MAX_TOKENS = {"query": 200, "draft": 2000}
REQUIRED_KEYS = ("plan", "not_allowed", "open_questions")
QUOTE_MARKS = "\"'`\u2018\u2019\u201c\u201d"
ID_PREFIX = re.compile(r"^\[?p\d{1,2}\]?\s*[,:.\-]?\s*", re.IGNORECASE)  # "P5, " or "[P5] " at quote start


def passage_ids(n: int) -> list[str]:
    """IDs shown to the model for n passages: P1 .. Pn."""
    return [f"P{i}" for i in range(1, n + 1)]


def citations_schema(n: int) -> dict:
    """Citation list schema where passage may only be one of the n IDs sent."""
    return {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "passage": {"type": "string", "enum": passage_ids(n)},
                "quote": {"type": "string"},
            },
            "required": ["passage", "quote"],
            "additionalProperties": False,
        },
    }


def draft_schema(n: int) -> dict:
    """Full draft response_format, built per call for n passages."""
    citations = citations_schema(n)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "draft",
            "schema": {
                "type": "object",
                "properties": {
                    "plan": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "step": {"type": "string"},
                                "why": {"type": "string"},
                                "citations": citations,
                            },
                            "required": ["step", "why", "citations"],
                            "additionalProperties": False,
                        },
                    },
                    "not_allowed": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "what": {"type": "string"},
                                "alternative": {"type": "string"},
                                "citations": citations,
                            },
                            "required": ["what", "alternative", "citations"],
                            "additionalProperties": False,
                        },
                    },
                    "open_questions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "question": {"type": "string"},
                                "why_unclear": {"type": "string"},
                            },
                            "required": ["question", "why_unclear"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["plan", "not_allowed", "open_questions"],
                "additionalProperties": False,
            },
        },
    }


class PlanningError(Exception):
    """The model output could not be used, even after one retry."""


def load_prompt(name: str) -> str:
    return (PROMPT_DIR / name).read_text(encoding="utf-8")


def extract_json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in model output")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("JSON is not an object")
    return value


def match_key(text: str) -> str:
    return normalize_text(text).lower()


def normalize_passage_id(value) -> str:
    """Accept 'P3', ' p3 ', '[P3]' as P3. Anything else stays as given and fails lookup."""
    return str(value or "").strip().strip("[]").strip().upper()


# ---------- does the quote back the claim? ----------
# A quote can be real (found on the page) and still not support the claim it is attached to.
# This check is deliberately simple and explainable: shared content terms, plus two modal rules.
SUPPORT_STOPWORDS = frozenset(
    "the and for are was were with that this these those from into onto than then there their they them "
    "such shall must will would should could may might can also any all each other only more most per via "
    "been being have has had not nor but its it's his her our your who whom which what when where why how "
    "under over upon about after before between within without".split()
)
ALIASES = (("two-factor", "twofactor"), ("two factor", "twofactor"), ("2fa", "twofactor"),
           ("algorithmic", "algo"), ("algorithms", "algo"), ("algorithm", "algo"))
RESTRICTION_WORDS = re.compile(
    r"\b(not|no|only|prohibit\w*|restrict\w*|cannot|discontinued|disallow\w*|mandatory|must|required|shall)\b"
)
STRONG_WORDS = re.compile(r"\b(must|mandatory|required|requires|only|shall|prohibited)\b")
MIN_SHARED_TERMS = 2
MIN_SHARED_RATIO = 0.3
AMENDMENT_MIN_TERMS = 3  # an amending sentence must share this many terms with the claim to replace it


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > 5 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def content_terms(text: str) -> set[str]:
    lowered = match_key(text)
    for phrase, alias in ALIASES:
        lowered = lowered.replace(phrase, alias)
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", lowered) if len(w) >= 3 and w not in SUPPORT_STOPWORDS}


def unsupported_reason(claim: str, quote: str, kind: str) -> str | None:
    """None if the quote backs the claim, otherwise a short reason. kind is 'plan' or 'not_allowed'."""
    claim_terms, quote_terms = content_terms(claim), content_terms(quote)
    shared = claim_terms & quote_terms
    if len(shared) < MIN_SHARED_TERMS and (not claim_terms or len(shared) / len(claim_terms) < MIN_SHARED_RATIO):
        return f"quote shares too few terms with the claim ({sorted(shared)})"
    quote_l, claim_l = match_key(quote), match_key(claim)
    if kind == "not_allowed" and not RESTRICTION_WORDS.search(quote_l):
        return "claims a restriction but the quote states none"
    if kind == "plan" and STRONG_WORDS.search(claim_l) and re.search(r"\bmay\b", quote_l) \
            and not STRONG_WORDS.search(quote_l):
        return "claim says must where the quote only says may"
    return None


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.;])\s+", text)
    return [s.strip() for s in parts if 30 <= len(s.strip()) <= 400]


def cite_name(passage) -> str:
    """The given file a citation names (e.g. the .docx for docs 06 and 07)."""
    return getattr(passage, "file", "") or f"{passage.doc_id}.pdf"


def _items(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _clean_quote(raw: dict) -> str:
    quote = str(raw.get("quote", "")).strip().strip(QUOTE_MARKS).strip()
    quote = ID_PREFIX.sub("", quote, count=1).strip()
    return quote.strip(QUOTE_MARKS).strip()  


def check_citation(raw: dict, passages_by_id: dict[str, Passage]) -> Citation | None:
    """Strict check: the quote must be in the passage the model named."""
    passage = passages_by_id.get(normalize_passage_id(raw.get("passage")))
    quote = _clean_quote(raw)
    if passage is None or len(quote) < MIN_QUOTE_CHARS:
        return None
    if match_key(quote) not in match_key(passage.text):
        return None
    return Citation(document=cite_name(passage), page=passage.page, quote=quote)


def find_citation(raw: dict, passages_by_id: dict[str, Passage]) -> tuple[Citation | None, bool]:
    """Strict check first. If that fails but the quote is verbatim in another sent passage,
    cite that passage instead. Returns (citation, relinked)."""
    citation = check_citation(raw, passages_by_id)
    if citation is not None:
        return citation, False
    quote = _clean_quote(raw)
    if len(quote) < MIN_QUOTE_CHARS:
        return None, False
    q = match_key(quote)
    for passage in passages_by_id.values():
        if q in match_key(passage.text):
            return Citation(document=cite_name(passage), page=passage.page, quote=quote), True
    return None, False


def explain_failure(raw: dict, passages_by_id: dict[str, Passage]) -> str:
    """Say why check_citation rejected this citation. Used for debugging and the write-up."""
    pid = normalize_passage_id(raw.get("passage"))
    passage = passages_by_id.get(pid)
    quote = _clean_quote(raw)
    if passage is None:
        return f"unknown passage id {raw.get('passage')!r}"
    if len(quote) < MIN_QUOTE_CHARS:
        return f"{pid}: quote shorter than {MIN_QUOTE_CHARS} characters"
    q = match_key(quote)
    elsewhere = [k for k, p in passages_by_id.items() if k != pid and q in match_key(p.text)]
    if elsewhere:
        return f"{pid}: wrong passage id, quote is in {', '.join(elsewhere)}"
    text = match_key(passage.text)
    low, high = 0, len(q)  # longest prefix of the quote that appears in the passage
    while low < high:
        mid = (low + high + 1) // 2
        if q[:mid] in text:
            low = mid
        else:
            high = mid - 1
    return (
        f"{pid} ({passage.doc_id} p{passage.page}): first {low} of {len(q)} characters match, "
        f"then differs at {q[low:low + 60]!r}"
    )


def verify(
    draft: dict, passages: list[Passage], amended_by: dict[str, list[str]] | None = None
) -> tuple[list[PlanStep], list[NotAllowed], list[OpenQuestion], Verification]:
    by_id = dict(zip(passage_ids(len(passages)), passages))
    amended_by = amended_by or {}
    doc_of = {cite_name(p): p.doc_id for p in passages}
    check = Verification()
    debug = bool(os.environ.get("PLANNER_DEBUG"))

    def verified_citations(raw_items) -> list[Citation]:
        kept: list[Citation] = []
        for raw in _items(raw_items):
            check.citations_checked += 1
            citation, relinked = find_citation(raw, by_id)
            if citation is None:
                check.citations_failed += 1
                if debug:
                    print(f"--- citation failed: {explain_failure(raw, by_id)}", file=sys.stderr)
                continue
            if relinked:
                check.citations_relinked += 1
                if debug:
                    print(f"--- citation relinked: {explain_failure(raw, by_id)}", file=sys.stderr)
            kept.append(citation)
        return kept

    def supporting(citations: list[Citation], claim: str, kind: str) -> list[Citation]:
        """Keep citations whose quote backs the claim. A claim left with none is dropped and counted."""
        kept = []
        for citation in citations:
            reason = unsupported_reason(claim, citation.quote, kind)
            if reason is None:
                kept.append(citation)
            elif debug:
                print(f"--- citation does not support claim: {reason} | claim: {claim[:80]}", file=sys.stderr)
        if citations and not kept:
            check.unsupported_claims += 1
        return kept

    def apply_amendments(citations: list[Citation], claim: str) -> tuple[list[Citation], str]:
        """If a citation comes from a document that a later sent document amends, and the later document
        has a sentence on the same point, cite the later document instead and say so."""
        claim_terms = content_terms(claim)
        for citation in citations:
            old = doc_of.get(citation.document)
            newer_docs = amended_by.get(old, []) if old else []
            best = None
            for p in passages:
                if p.doc_id not in newer_docs:
                    continue
                for sentence in sentences(p.text):
                    score = len(claim_terms & content_terms(sentence))
                    if score >= AMENDMENT_MIN_TERMS and (best is None or score > best[0]):
                        best = (score, p, sentence)
            if best:
                _, p, sentence = best
                newer = Citation(document=cite_name(p), page=p.page, quote=sentence)
                rest = [c for c in citations if doc_of.get(c.document) != old and c != newer]
                check.amendments_applied += 1
                if debug:
                    print(f"--- amendment applied: {old} -> {p.doc_id} p{p.page}", file=sys.stderr)
                return [newer] + rest, f"Relies on {p.doc_id}, which amends {old}."
        return citations, ""

    plan: list[PlanStep] = []
    for raw in _items(draft.get("plan")):
        check.claims += 1
        step, why = str(raw.get("step", "")), str(raw.get("why", ""))
        citations = supporting(verified_citations(raw.get("citations")), f"{step} {why}", "plan")
        if citations:
            citations, relies_on = apply_amendments(citations, f"{step} {why}")
            plan.append(PlanStep(step=step, why=why, citations=citations, relies_on=relies_on))
        else:
            check.dropped_claims += 1

    not_allowed: list[NotAllowed] = []
    for raw in _items(draft.get("not_allowed")):
        check.claims += 1
        what, alternative = str(raw.get("what", "")), str(raw.get("alternative", ""))
        citations = supporting(verified_citations(raw.get("citations")), what, "not_allowed")
        if citations:
            citations, relies_on = apply_amendments(citations, f"{what} {alternative}")
            not_allowed.append(NotAllowed(what=what, alternative=alternative, citations=citations, relies_on=relies_on))
        else:
            check.dropped_claims += 1

    open_questions = [
        OpenQuestion(
            question=str(raw.get("question", "")),
            why_unclear=str(raw.get("why_unclear", "")),
        )
        for raw in _items(draft.get("open_questions"))
    ]
    return plan, not_allowed, open_questions, check


class Planner:
    def __init__(
        self,
        clients: dict[str, LLMClient],
        retriever: Retriever,
        prompts: dict[str, str] | None = None,
        max_tokens: dict[str, int] | None = None,
    ) -> None:
        self.clients = clients
        self.retriever = retriever
        self.prompts = prompts or {
            "query": load_prompt("queries.txt"),
            "draft": load_prompt("draft.txt"),
        }
        self.max_tokens = max_tokens or MAX_TOKENS

    async def plan(self, scenario: str) -> PlanResponse:
        usage = Usage()
        queries = await self._queries(scenario, usage)
        passages = self._retrieve([scenario, *queries])  # scenario text always searched
        if not passages:
            raise PlanningError("no usable passages were retrieved for this scenario")
        draft = await self._draft(scenario, passages, usage)
        amended_by = getattr(self.retriever, "amended_by", {}) or {}
        plan, not_allowed, open_questions, verification = verify(draft, passages, amended_by)
        return PlanResponse(
            plan=plan,
            not_allowed=not_allowed,
            open_questions=open_questions,
            usage=usage,
            verification=verification,
        )

    async def _call(
        self, step: str, user: str, usage: Usage, response_format: dict | None = None
    ) -> LLMResponse:
        extra = {} if response_format is None else {"response_format": response_format}
        response = await self.clients[step].complete(
            self.prompts[step], user, max_tokens=self.max_tokens[step], **extra
        )
        if os.environ.get("PLANNER_DEBUG"):
            print(f"--- raw {step} output ---\n{response.text}\n---", file=sys.stderr)
        usage.cost_usd += response.cost_usd
        usage.input_tokens += response.input_tokens
        usage.output_tokens += response.output_tokens
        usage.latency_ms += response.latency_ms
        usage.models.append(ModelUse(step=step, model=response.model_id))
        return response

    async def _queries(self, scenario: str, usage: Usage) -> list[str]:
        response = await self._call("query", f"Scenario: {scenario}", usage)
        try:
            raw = extract_json(response.text).get("queries", [])
            cleaned = [q.strip() for q in raw if isinstance(q, str) and q.strip()]
            if cleaned:
                return cleaned[:3]
        except (ValueError, AttributeError):
            pass
        return [scenario]  # fall back to the scenario text itself

    def _retrieve(self, queries: list[str]) -> list[Passage]:
        """Round-robin merge: every query's best hit comes before any query's second hit,
        so one long query cannot crowd out the others. Then add pages from documents
        that amend a selected document (from the register), replacing the lowest-ranked pages."""
        cleaned = list(dict.fromkeys(q.strip() for q in queries if q and q.strip()))
        ranked_lists = [[hit.passage for hit in self.retriever.search(q, k=TOP_K)] for q in cleaned]
        seen: set[tuple[str, int]] = set()
        merged: list[Passage] = []
        for rank in range(TOP_K):
            for hits in ranked_lists:
                if rank >= len(hits) or len(merged) == TOP_K:
                    continue
                passage = hits[rank]
                key = (passage.doc_id, passage.page)
                if key not in seen:
                    seen.add(key)
                    merged.append(passage)
        return self._add_amendments(merged, " ".join(cleaned))

    def _add_amendments(self, merged: list[Passage], query: str) -> list[Passage]:
        amended_by = getattr(self.retriever, "amended_by", None)
        search_in = getattr(self.retriever, "search_in", None)
        if not amended_by or search_in is None or not query:
            return merged
        present = {p.doc_id for p in merged}
        needed = [a for p in merged for a in amended_by.get(p.doc_id, []) if a not in present]
        extras: list[Passage] = []
        for doc_id in dict.fromkeys(needed):
            if len(extras) == MAX_AMENDMENT_PAGES:
                break
            hits = search_in(query, {doc_id}, k=1)
            if hits:
                extras.append(hits[0].passage)
        if not extras:
            return merged
        return merged[: TOP_K - len(extras)] + extras

    async def _draft(self, scenario: str, passages: list[Passage], usage: Usage) -> dict:
        ids = passage_ids(len(passages))
        amends_of = getattr(self.retriever, "amends_of", {}) or {}
        blocks = [
            f"[{pid}] document={cite_name(p)} page={p.page} status={p.status}"
            + (f" amends={','.join(amends_of[p.doc_id])}" if p.doc_id in amends_of else "")
            + f"\n{p.text[:PASSAGE_CHARS]}"
            for pid, p in zip(ids, passages)
        ]
        user = (
            f"Scenario: {scenario}\n\n"
            f"Passage IDs you may cite: {', '.join(ids)}\n\n"
            "Passages:\n\n" + "\n\n".join(blocks)
        )
        schema = draft_schema(len(passages))
        for _ in range(2):
            response = await self._call("draft", user, usage, response_format=schema)
            try:
                data = extract_json(response.text)
            except ValueError:
                continue
            if all(key in data for key in REQUIRED_KEYS):
                return data
        raise PlanningError("the drafting model did not return the required JSON shape after 2 attempts")


async def _main(scenario: str) -> None:
    from compliance_planner.config import load_models
    from compliance_planner.llm import build_client
    from compliance_planner.resilience import CostLedger, ResilientClient, load_caps
    from compliance_planner.retrieval import build_default_retriever

    config = next(iter(load_models().values()))
    client = ResilientClient([(build_client(config), config)], CostLedger(load_caps()))
    planner = Planner({"query": client, "draft": client}, build_default_retriever())
    result = await planner.plan(scenario)
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    default = "A broker wants to let its retail clients run their own Python strategies through its trading API."
    asyncio.run(_main(" ".join(sys.argv[1:]) or default))