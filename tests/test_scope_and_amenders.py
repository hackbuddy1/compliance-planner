from types import SimpleNamespace

from compliance_planner.planner import MAX_AMENDMENT_PAGES, SCOPE_OVERRIDE_SCORE, TOP_K, Planner
from compliance_planner.retrieval import Passage


def page(doc, n):
    return Passage(doc, n, "algo provider exchange", "in_force")


class Retriever:
    def __init__(self, results, extra, amends_of, score=1.0):
        self.results, self.extra, self.score = results, extra, score
        self.amended_by, self.amends_of = {}, amends_of

    def search(self, query, k):
        return [SimpleNamespace(passage=p, score=self.score) for p in self.results.get(query, [])[:k]]

    def search_in(self, query, doc_ids, k=1):
        hits = [h for h in self.extra if h[0].doc_id in doc_ids][:k]
        return [SimpleNamespace(passage=p, score=s) for p, s in hits]


def make(retriever):
    return Planner({}, retriever, prompts={"query": "q", "draft": "d"})


def test_amending_docs_are_checked_even_when_amended_doc_is_not_selected():
    base = [page("11", i) for i in range(1, TOP_K + 1)]
    extra = [(page("08", 1), 9.0), (page("08", 2), 8.0), (page("02", 2), 5.0)]
    retriever = Retriever({"s": base}, extra, amends_of={"08": ["05"], "02": ["01"]})
    retriever.amended_by = {"05": ["08"]}
    merged = make(retriever)._retrieve(["s"])
    added = [(p.doc_id, p.page) for p in merged if p.doc_id in {"08", "02"}]
    assert len(merged) == TOP_K
    assert added == [("08", 1), ("02", 2), ("08", 2)]  # one page per document first, best score first
    assert len(added) <= MAX_AMENDMENT_PAGES


def test_out_of_scope_is_ignored_when_search_finds_a_strong_match():
    retriever = Retriever({"s": [page("09", 2)]}, [], {}, score=SCOPE_OVERRIDE_SCORE + 1)
    assert make(retriever)._strong_match("s")
    weak = Retriever({"s": [page("11", 45)]}, [], {}, score=SCOPE_OVERRIDE_SCORE - 4)
    assert not make(weak)._strong_match("s")