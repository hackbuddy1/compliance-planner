from types import SimpleNamespace

from compliance_planner.planner import MAX_AMENDMENT_PAGES, TOP_K, Planner
from compliance_planner.retrieval import BM25Retriever, Passage, amendment_maps


def page(doc: str, n: int, text: str = "algo provider exchange") -> Passage:
    return Passage(doc, n, text, "in_force")


class FakeRetriever:
    def __init__(self, results, extra, amended_by, amends_of=None):
        self.results, self.extra = results, extra
        self.amended_by, self.amends_of = amended_by, amends_of or {}
        self.search_in_calls = []

    def search(self, query, k):
        return [SimpleNamespace(passage=p, score=1.0) for p in self.results.get(query, [])[:k]]

    def search_in(self, query, doc_ids, k=1):
        self.search_in_calls.append(doc_ids)
        return [SimpleNamespace(passage=p, score=1.0) for p in self.extra if p.doc_id in doc_ids][:k]


def planner(retriever) -> Planner:
    return Planner({}, retriever, prompts={"query": "q", "draft": "d"})


def test_amending_document_is_added_and_total_stays_at_top_k():
    base = [page("05", i) for i in range(1, TOP_K + 1)]
    retriever = FakeRetriever({"s": base}, extra=[page("08", 2)], amended_by={"05": ["08"]})
    merged = planner(retriever)._retrieve(["s"])
    assert len(merged) == TOP_K
    assert merged[-1].doc_id == "08"
    assert [p.page for p in merged[:-1]] == list(range(1, TOP_K))


def test_nothing_added_when_amending_document_already_present():
    retriever = FakeRetriever({"s": [page("05", 1), page("08", 3)]}, extra=[page("08", 2)], amended_by={"05": ["08"]})
    merged = planner(retriever)._retrieve(["s"])
    assert [(p.doc_id, p.page) for p in merged] == [("05", 1), ("08", 3)]
    assert retriever.search_in_calls == []


def test_at_most_max_amendment_pages_are_added():
    base = [page("01", 1), page("05", 1), page("13", 1)]
    extra = [page("02", 1), page("08", 1), page("14", 1)]
    retriever = FakeRetriever({"s": base}, extra, amended_by={"01": ["02"], "05": ["08"], "13": ["14"]})
    merged = planner(retriever)._retrieve(["s"])
    added = [p.doc_id for p in merged if p.doc_id in {"02", "08", "14"}]
    assert len(added) == MAX_AMENDMENT_PAGES


def test_search_in_only_returns_requested_documents():
    retriever = BM25Retriever([
        page("05", 1, "static ip whitelisted by the broker"),
        page("08", 1, "algo provider shall not interface with the exchange directly"),
        page("03", 1, "two factor authentication for api access"),
        page("11", 1, "threshold order per second set at ten"),
    ])
    hits = retriever.search_in("algo provider exchange", {"08"}, k=3)
    assert [h.passage.doc_id for h in hits] == ["08"]
    assert retriever.search_in("algo provider exchange", {"05"}, k=3) == []  # 05 has none of the words


def test_amendment_maps_follow_register_and_skip_superseded():
    register = {
        "08": SimpleNamespace(status="in_force", amends=["05", "06"]),
        "14": SimpleNamespace(status="in_force", amends=["13"]),
        "13": SimpleNamespace(status="superseded", amends=[]),
        "99": SimpleNamespace(status="superseded", amends=["05"]),
    }
    amended_by, amends_of = amendment_maps(register)
    assert amended_by == {"05": ["08"], "06": ["08"], "13": ["14"]}
    assert amends_of == {"08": ["05", "06"], "14": ["13"]}

ANNEX = Passage("05_NSE_2025-07-22_Annexure-I_Operational-Modalities", 4,
                "6.2.1 Algo providers shall submit the empanelment undertaking in the format provided in Annexure 1 "
                "along with the application for empanelment.", "in_force")
CORRIGENDUM = Passage("08_NSE_2025-09-19_Corrigendum", 2,
                      'Para 8 of the Undertaking contained in Annexure 1 shall be read as "I/We undertake that the '
                      'product design shall be compatible with the trading system". Algo provider empanelment undertaking '
                      "is revised accordingly.", "in_force")
AMENDED_BY = {ANNEX.doc_id: [CORRIGENDUM.doc_id]}


def draft_citing(passage_id: str, quote: str, step: str) -> dict:
    return {"plan": [{"step": step, "why": "", "citations": [{"passage": passage_id, "quote": quote}]}],
            "not_allowed": [], "open_questions": []}


def test_claim_on_amended_rule_cites_the_amending_document():
    from compliance_planner.planner import verify

    draft = draft_citing("P1", "submit the empanelment undertaking in the format provided in Annexure 1",
                         "Algo providers must submit the empanelment undertaking in the Annexure 1 format.")
    plan, _, _, check = verify(draft, [ANNEX, CORRIGENDUM], AMENDED_BY)
    assert check.amendments_applied == 1
    assert plan[0].citations[0].document == f"{CORRIGENDUM.doc_id}.pdf"
    assert all(not c.document.startswith("05_") for c in plan[0].citations)  # replaced rule no longer cited
    assert plan[0].relies_on == f"Relies on {CORRIGENDUM.doc_id}, which amends {ANNEX.doc_id}."


def test_unrelated_claim_keeps_its_citation():
    from compliance_planner.planner import verify

    other = Passage(ANNEX.doc_id, 9, "Trading members shall tag every algo order with the exchange provided algo ID "
                    "so that each order can be traced.", "in_force")
    draft = draft_citing("P1", "tag every algo order with the exchange provided algo ID",
                         "Tag every algo order with the exchange provided algo ID.")
    plan, _, _, check = verify(draft, [other, CORRIGENDUM], AMENDED_BY)
    assert check.amendments_applied == 0
    assert plan[0].citations[0].page == 9 and plan[0].relies_on == ""


def test_partial_amendment_does_not_replace_a_closer_quote():
    """Doc 02 changes doc 01's timelines only: a claim about registration keeps its doc 01 citation."""
    from compliance_planner.planner import verify

    framework = Passage("01_SEBI_2025-02-04_Retail-Algo-Framework", 2,
                        "All algo orders shall be tagged with a unique identifier provided by the stock exchange "
                        "and every algo strategy shall be registered with the exchange.", "in_force")
    glide = Passage("02_SEBI_2025-09-30_Glide-Path", 2,
                    "Exchanges shall register the algo strategies of brokers in phases from the revised date.", "in_force")
    draft = draft_citing("P1", "every algo strategy shall be registered with the exchange",
                         "Every algo strategy must be registered with the exchange and tagged with a unique identifier.")
    plan, _, _, check = verify(draft, [framework, glide], {framework.doc_id: [glide.doc_id]})
    assert check.amendments_applied == 0
    assert plan[0].citations[0].document.startswith("01_")
