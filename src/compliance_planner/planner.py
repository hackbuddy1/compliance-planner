from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
from pathlib import Path

from compliance_planner.llm.base import LLMClient, LLMResponse
from compliance_planner.retrieval import Passage, Retriever, tokenize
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
TOP_K = int(os.environ.get("PLANNER_TOP_K", "12"))  # pages sent to the draft model; 12 suits small local models
MAX_AMENDMENT_PAGES = 3   # pages from amending documents added to the TOP_K set
SCOPE_OVERRIDE_SCORE = 20.0  # a search match this strong means the rulebooks do cover the scenario
EXCERPT_CHARS = 900       # characters of each page shown: its sentences that best match the searches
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


def draft_shape_ok(text: str) -> bool:
    """True if the reply is a JSON object with the three required sections."""
    try:
        data = extract_json(text)
    except ValueError:
        return False
    return all(key in data for key in REQUIRED_KEYS)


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
           ("second factor", "twofactor"),
           ("algorithmic", "algo"), ("algorithms", "algo"), ("algorithm", "algo"))
RESTRICTION_WORDS = re.compile(
    r"\b(not|no|only|prohibit\w*|restrict\w*|cannot|discontinued|disallow\w*|mandatory|must|required|shall)\b"
)
PROHIBITION = re.compile(
    r"\b(shall not|must not|may not|cannot|can not|not (?:be )?(?:allowed|permitted)|prohibited|forbidden|disallowed)\b"
)
STRONG_WORDS = re.compile(r"\b(must|mandatory|required|requires|only|shall|prohibited)\b")
MIN_SHARED_TERMS = 2
MIN_SHARED_RATIO = 0.3
AMENDMENT_MIN_TERMS = 3  # an amending sentence must share this many terms with the claim to replace it
AMENDMENT_RELATIVE = 0.6  # ...and at least this share of the terms the original quote shares with it
REPAIR_MIN_TERMS = 3     # a same-page sentence may replace a failed quote if it shares this many terms
EVIDENCE_MIN_TERMS = 4   # a sentence from another sent page is added if it shares this many terms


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


def excerpt(text: str, queries: list[str], limit: int = EXCERPT_CHARS) -> str:
    """The sentences of a page that share the most terms with the searches, kept in page order and
    joined with ' ... ', up to `limit` characters. Each sentence is verbatim page text, so a quote
    copied from one sentence still passes the substring check against the full page."""
    if len(text) <= limit:
        return text
    terms = {t for q in queries for t in tokenize(q)}
    parts = [s.strip() for s in re.split(r"(?<=[.;:])\s+", text) if s.strip()]
    ranked = sorted(range(len(parts)), key=lambda i: -len(terms & set(tokenize(parts[i]))))
    chosen, used = set(), 0
    for i in ranked:
        piece = parts[i][:limit]
        if used + len(piece) > limit and chosen:
            continue
        chosen.add(i)
        used += len(piece) + 5
        if used >= limit:
            break
    return " ... ".join(parts[i][:limit] for i in sorted(chosen))


def best_sentence(passage, claim_terms: set[str], min_terms: int) -> tuple[int, str] | None:
    """The sentence of a page that shares the most content terms with a claim, if at least min_terms."""
    best = None
    for sentence in sentences(passage.text):
        score = len(claim_terms & content_terms(sentence))
        if score >= min_terms and (best is None or score > best[0]):
            best = (score, sentence)
    return best


EXCEPTION_START = re.compile(r"^(however|provided that|provided further|except|notwithstanding)\b", re.IGNORECASE)
EXCEPTION_WINDOW = 3  # sentences after the quoted one that are checked for an exception


def following_exception(passage, quote: str) -> str | None:
    """The sentence that qualifies a quoted rule, if one follows it closely on the same page.
    Rules are often stated generally and then narrowed ("all strategies shall be run on the broker's
    servers ... However, Tech Savvy client is required to host the Algo ... at their end"). A step that
    cites only the general sentence would state the rule wrongly for the excepted case."""
    parts = [s.strip() for s in re.split(r"(?<=[.;])\s+|(?<=[.;]['\"\u201d])\s+", passage.text) if s.strip()]
    q = match_key(quote)
    for i, part in enumerate(parts):
        if q[:60] and q[:60] in match_key(part):
            for nxt in parts[i + 1 : i + 1 + EXCEPTION_WINDOW]:
                text = nxt.strip(QUOTE_MARKS).strip()
                if EXCEPTION_START.search(text) and MIN_QUOTE_CHARS <= len(text) <= 400:
                    return text
            return None
    return None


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

    def verified_citations(raw_items, claim: str = "") -> list[Citation]:
        kept: list[Citation] = []
        for raw in _items(raw_items):
            check.citations_checked += 1
            citation, relinked = find_citation(raw, by_id)
            if citation is None:
                check.citations_failed += 1
                if debug:
                    print(f"--- citation failed: {explain_failure(raw, by_id)}", file=sys.stderr)
                page = by_id.get(normalize_passage_id(raw.get("passage")))
                repair = best_sentence(page, content_terms(claim), REPAIR_MIN_TERMS) if page and claim else None
                if repair:  # the model miscopied: cite the page's own sentence that supports the claim
                    check.quotes_repaired += 1
                    kept.append(Citation(document=cite_name(page), page=page.page, quote=repair[1]))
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
            if not newer_docs:
                continue
            already = [c for c in citations if doc_of.get(c.document) in newer_docs]
            if already:  # the amending document is cited too: rely on it, drop the replaced rule
                rest = [c for c in citations if doc_of.get(c.document) != old]
                check.amendments_applied += 1
                return rest, f"Relies on {doc_of[already[0].document]}, which amends {old}."
            # An amendment may change only part of a document (doc 02 changes doc 01's timelines only).
            # Replace the citation only if the amending text is nearly as close to the claim as the quote.
            old_score = len(claim_terms & content_terms(citation.quote))
            floor = max(AMENDMENT_MIN_TERMS, math.ceil(AMENDMENT_RELATIVE * old_score))
            best = None
            for p in passages:
                if p.doc_id not in newer_docs:
                    continue
                for sentence in sentences(p.text):
                    score = len(claim_terms & content_terms(sentence))
                    if score >= floor and (best is None or score > best[0]):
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

    def add_evidence(citations: list[Citation], claim: str) -> list[Citation]:
        """Add the best-supporting sentence from another sent page, if one clearly backs the claim."""
        cited = {(c.document, c.page) for c in citations}
        terms, best = content_terms(claim), None
        for p in passages:
            if (cite_name(p), p.page) in cited:
                continue
            found = best_sentence(p, terms, EVIDENCE_MIN_TERMS)
            if found and (best is None or found[0] > best[0]):
                best = (found[0], p, found[1])
        if best is None:
            return citations
        check.citations_added += 1
        return citations + [Citation(document=cite_name(best[1]), page=best[1].page, quote=best[2])]

    page_of = {(cite_name(p), p.page): p for p in passages}
    def rescue(claim: str, kind: str) -> list[Citation]:
        """The model's citations did not back the claim. If another sent page has a sentence that does,
        cite it instead of dropping the claim. The claim still counts as unsupported in the metrics."""
        terms, best = content_terms(claim), None
        for p in passages:
            found = best_sentence(p, terms, EVIDENCE_MIN_TERMS)
            if found and unsupported_reason(claim, found[1], kind) is None \
                    and (best is None or found[0] > best[0]):
                best = (found[0], p, found[1])
        if best is None:
            return []
        check.claims_rescued += 1
        if debug:
            print(f"--- claim rescued with {best[1].doc_id} p{best[1].page}", file=sys.stderr)
        return [Citation(document=cite_name(best[1]), page=best[1].page, quote=best[2])]


    def add_exception(citations: list[Citation]) -> tuple[list[Citation], str]:
        """If a cited rule is narrowed by the next sentences of its page, return the citations with the
        exception added, and the exception text to append to the claim."""
        for citation in citations:
            page = page_of.get((citation.document, citation.page))
            exception = following_exception(page, citation.quote) if page else None
            if exception and not any(match_key(exception) in match_key(c.quote) for c in citations):
                check.exceptions_added += 1
                if debug:
                    print(f"--- exception added from {citation.document} p{citation.page}", file=sys.stderr)
                extra = Citation(document=citation.document, page=citation.page, quote=exception)
                return citations + [extra], f" Exception: {exception}"
        return citations, ""

    plan: list[PlanStep] = []
    for raw in _items(draft.get("plan")):
        check.claims += 1
        step, why = str(raw.get("step", "")), str(raw.get("why", ""))
        claim = f"{step} {why}"
        citations = supporting(verified_citations(raw.get("citations"), claim), claim, "plan") \
            or rescue(claim, "plan")
        if citations:
            citations, relies_on = apply_amendments(add_evidence(citations, claim), claim)
            citations, exception = add_exception(citations)
            plan.append(PlanStep(step=step + exception, why=why, citations=citations, relies_on=relies_on))
        else:
            check.dropped_claims += 1

    not_allowed: list[NotAllowed] = []
    for raw in _items(draft.get("not_allowed")):
        check.claims += 1
        what, alternative = str(raw.get("what", "")), str(raw.get("alternative", ""))
        # The forbidden action and its compliant alternative together are what the citation must back:
        # the rule usually states the alternative ("must use two factor"), not the banned action itself.
        claim = f"{what} {alternative}".strip()
        citations = supporting(verified_citations(raw.get("citations"), claim), claim, "not_allowed") \
            or rescue(claim, "not_allowed")
        if citations:
            citations, relies_on = apply_amendments(add_evidence(citations, what), f"{what} {alternative}")
            citations, exception = add_exception(citations)
            not_allowed.append(NotAllowed(what=what, alternative=alternative + exception, citations=citations,
                                          relies_on=relies_on))
        else:
            check.dropped_claims += 1

    # A plan step that states a prohibition, backed by a quote that itself restricts, is a restriction:
    # report it under not_allowed so the answer says plainly what may not be done.
    for step in list(plan):
        if PROHIBITION.search(match_key(step.step)) and any(RESTRICTION_WORDS.search(match_key(c.quote)) for c in step.citations):
            plan.remove(step)
            not_allowed.append(NotAllowed(what=step.step, alternative=step.why, citations=step.citations,
                                          relies_on=step.relies_on))
            check.restrictions_moved += 1

    open_questions = [
        OpenQuestion(
            question=str(raw.get("question", "")),
            why_unclear=str(raw.get("why_unclear", "")),
        )
        for raw in _items(draft.get("open_questions"))
    ]
    return plan, not_allowed, open_questions, check


CHECKLIST_PATH = Path("config/checklist.yaml")


def load_checklist(path: Path = CHECKLIST_PATH) -> list[dict]:
    if not path.exists():
        return []
    import yaml

    return list((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("items", []))


def _plain(text: str) -> str:
    """Lower case, hyphens as spaces: 'Two-Factor' and 'two factor' compare equal."""
    return match_key(text).replace("-", " ")


def response_text(plan, not_allowed, open_questions) -> str:
    parts = [f"{s.step} {s.why} " + " ".join(c.quote for c in s.citations) for s in plan]
    parts += [f"{x.what} {x.alternative} " + " ".join(c.quote for c in x.citations) for x in not_allowed]
    parts += [f"{q.question} {q.why_unclear}" for q in open_questions]
    return _plain(" ".join(parts))


def checklist_steps(scenario: str, answer_text: str, items: list[dict], retriever) -> list[PlanStep]:
    """Plan steps for checklist points the scenario raises but the answer misses. Each step is a sentence
    quoted verbatim from an in-force document, so nothing is invented."""
    scen = _plain(scenario)
    answer_text = _plain(answer_text)
    steps: list[PlanStep] = []
    for item in items:
        groups = item.get("applies_when", [])
        if not groups or not all(any(_plain(w) in scen for w in group) for group in groups):
            continue
        if any(re.search(rf"\b{re.escape(_plain(w))}\b", answer_text) for w in item.get("covered_by", [])):
            continue
        wanted = [_plain(w) for w in item.get("must_contain", [])]
        terms = content_terms(item.get("query", ""))
        best = None  # (overlap with the query, -length, passage, sentence) across the top in-force pages
        for hit in retriever.search(item.get("query", ""), k=8):
            passage = hit.passage
            if passage.status != "in_force":
                continue
            for x in sentences(passage.text):
                if len(x) < 60 or x.rstrip().lower().endswith(("i.e.", "e.g.", "viz.")) \
                        or re.search(r"page \d+ of \d+", x, re.IGNORECASE):  # skip text run into a page header
                    continue
                if any(w in _plain(x) for w in wanted):
                    key = (len(terms & content_terms(x)), -len(x))
                    if best is None or key > best[:2]:
                        best = (*key, passage, x)
        if best:
            _, _, passage, quote = best
            steps.append(PlanStep(
                step=f"{item.get('label', 'Checklist')}: {quote}",
                why="A point the documents require for this kind of setup; the drafted plan did not cover it.",
                citations=[Citation(document=cite_name(passage), page=passage.page, quote=quote)],
            ))
    return steps


class Planner:
    def __init__(
        self,
        clients: dict[str, LLMClient],
        retriever: Retriever,
        prompts: dict[str, str] | None = None,
        max_tokens: dict[str, int] | None = None,
        checklist: list[dict] | None = None,
    ) -> None:
        self.clients = clients
        self.retriever = retriever
        self.prompts = prompts or {
            "query": load_prompt("queries.txt"),
            "draft": load_prompt("draft.txt"),
        }
        self.max_tokens = max_tokens or MAX_TOKENS
        self.checklist = load_checklist() if checklist is None else checklist

    async def plan(self, scenario: str) -> PlanResponse:
        usage = Usage()
        queries, out_of_scope = await self._understand(scenario, usage)
        if out_of_scope and self._strong_match(scenario):
            out_of_scope = ""  # the model said out of scope, but the rulebooks clearly discuss this
        if out_of_scope:
            # The query model judged that these rulebooks do not govern the scenario. Inventing rules
            # from loosely related pages would be wrong, so say so instead of drafting a plan.
            note = out_of_scope
            return PlanResponse(
                plan=[], not_allowed=[],
                open_questions=[OpenQuestion(
                    question="The provided SEBI and NSE documents do not cover this scenario.",
                    why_unclear=note,
                )],
                usage=usage, verification=Verification(out_of_scope=True),
            )
        passages = self._retrieve([scenario, *queries])  # scenario text always searched
        if not passages:
            raise PlanningError("no usable passages were retrieved for this scenario")
        draft = await self._draft(scenario, passages, usage, [scenario, *queries])
        amended_by = getattr(self.retriever, "amended_by", {}) or {}
        plan, not_allowed, open_questions, verification = verify(draft, passages, amended_by)
        if not plan and not_allowed:
            # Something is forbidden but no compliant route was written. The answer must say how to
            # comply, so ask once more for only the steps that reach the allowed alternative.
            plan = await self._plan_for_alternatives(scenario, passages, usage, queries, not_allowed,
                                                     amended_by, verification)
        added = checklist_steps(scenario, response_text(plan, not_allowed, open_questions),
                                self.checklist, self.retriever)
        plan += added
        verification.checklist_steps_added = len(added)
        return PlanResponse(
            plan=plan,
            not_allowed=not_allowed,
            open_questions=open_questions,
            usage=usage,
            verification=verification,
        )

    async def _call(
        self, step: str, user: str, usage: Usage, response_format: dict | None = None,
        validate=None,
    ) -> LLMResponse:
        extra = {} if response_format is None else {"response_format": response_format}
        if validate is not None and getattr(self.clients[step], "supports_validate", False):
            extra["validate"] = validate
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

    def _strong_match(self, scenario: str) -> bool:
        """True when the best page for the scenario text scores at least SCOPE_OVERRIDE_SCORE."""
        hits = self.retriever.search(scenario, k=1)
        return bool(hits) and getattr(hits[0], "score", 0.0) >= SCOPE_OVERRIDE_SCORE
    async def _understand(self, scenario: str, usage: Usage) -> tuple[list[str], str]:
        """Search queries for the scenario, plus a note if the query model judged it out of scope
        (empty string when in scope). Returned, not stored: one planner serves parallel requests."""
        response = await self._call("query", f"Scenario: {scenario}", usage)
        out_of_scope, queries = "", [scenario]  # fall back to the scenario text itself
        try:
            data = extract_json(response.text)
            if data.get("in_scope") is False:  # only an explicit false counts; anything else means in scope
                out_of_scope = str(data.get("scope_note") or "The documents do not address this scenario.")
            raw = data.get("queries", [])
            cleaned = [q.strip() for q in raw if isinstance(q, str) and q.strip()]
            if cleaned:
                queries = cleaned[:3]
        except (ValueError, AttributeError):
            pass
        return queries, out_of_scope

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
        # Amending documents (corrigenda, glide paths) hold the current wording but often rank low,
        # because they are short. So they are searched on every question: first those that amend a
        # page already selected, then every other amending document. One page per document first,
        # then second pages, until MAX_AMENDMENT_PAGES are added.
        present = {p.doc_id for p in merged}
        seen = {(p.doc_id, p.page) for p in merged}
        triggered = [a for p in merged for a in amended_by.get(p.doc_id, []) if a not in present]
        amends_of = getattr(self.retriever, "amends_of", {}) or {}
        others = [a for a in amends_of if a not in present and a not in triggered]
        rounds: list[list] = [[], []]
        for doc_id in dict.fromkeys(triggered + others):
            for n, hit in enumerate(search_in(query, {doc_id}, k=2)):
                if (hit.passage.doc_id, hit.passage.page) not in seen:
                    rounds[min(n, 1)].append(hit)
        extras: list[Passage] = []
        for hits in rounds:
            first = [h for h in hits if h.passage.doc_id in triggered]
            rest = sorted((h for h in hits if h.passage.doc_id not in triggered), key=lambda h: -h.score)
            for hit in first + rest:
                if len(extras) < MAX_AMENDMENT_PAGES:
                    extras.append(hit.passage)
        if not extras:
            return merged
        return merged[: TOP_K - len(extras)] + extras

    async def _plan_for_alternatives(self, scenario, passages, usage, queries, not_allowed,
                                     amended_by, verification) -> list[PlanStep]:
        listed = "\n".join(f"- Not allowed: {x.what} Nearest allowed alternative: {x.alternative}"
                           for x in not_allowed)
        follow_up = (
            "\n\nA first answer found these points not allowed:\n" + listed + "\n"
            "Its plan was empty. Now write the plan: the concrete steps the party must take to reach the "
            "allowed alternative (for example registration, empanelment, using a registered broker or "
            "algo provider, unique API keys, static IP, two-factor login, algo tagging), each with a "
            "citation from the passages. Put these steps in \"plan\". Return the same not_allowed items."
        )
        try:
            draft = await self._draft(scenario, passages, usage, [scenario, *queries], follow_up)
        except PlanningError:
            return []
        plan, _, _, extra = verify({"plan": draft.get("plan", []), "not_allowed": [], "open_questions": []},
                                   passages, amended_by)
        for field, value in extra:
            if isinstance(value, int) and not isinstance(value, bool):
                setattr(verification, field, getattr(verification, field) + value)
        verification.plan_follow_up = True
        return plan

    async def _draft(self, scenario: str, passages: list[Passage], usage: Usage,
                     queries: list[str] | None = None, follow_up: str = "") -> dict:
        ids = passage_ids(len(passages))
        amends_of = getattr(self.retriever, "amends_of", {}) or {}
        blocks = [
            f"[{pid}] document={cite_name(p)} page={p.page} status={p.status}"
            + (f" amends={','.join(amends_of[p.doc_id])}" if p.doc_id in amends_of else "")
            + f"\n{excerpt(p.text, queries or [scenario])}"
            for pid, p in zip(ids, passages)
        ]
        user = (
            f"Scenario: {scenario}\n\n"
            f"Passage IDs you may cite: {', '.join(ids)}\n\n"
            "Passages:\n\n" + "\n\n".join(blocks) + follow_up
        )
        schema = draft_schema(len(passages))
        for _ in range(2):
            response = await self._call("draft", user, usage, response_format=schema, validate=draft_shape_ok)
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