from types import SimpleNamespace

from compliance_planner.planner import TOP_K, Planner, explain_failure


def passage(doc: str, page: int, text: str = "x") -> SimpleNamespace:
    return SimpleNamespace(doc_id=doc, page=page, text=text, status="in_force")


class FakeRetriever:
    def __init__(self, results: dict[str, list]) -> None:
        self.results = results

    def search(self, query: str, k: int):
        return [SimpleNamespace(passage=p, score=10.0 - i) for i, p in enumerate(self.results.get(query, [])[:k])]


def planner_with(results: dict[str, list]) -> Planner:
    return Planner({}, FakeRetriever(results), prompts={"query": "q", "draft": "d"})


def test_every_query_gets_its_best_hit_in():
    long_query = [passage("A", i) for i in range(1, TOP_K + 4)]
    planner = planner_with({"scenario": long_query, "q1": [passage("B", 1)], "q2": [passage("C", 1)]})
    merged = planner._retrieve(["scenario", "q1", "q2"])
    assert len(merged) == TOP_K
    assert [(p.doc_id, p.page) for p in merged[:3]] == [("A", 1), ("B", 1), ("C", 1)]


def test_duplicate_pages_and_queries_are_merged_once():
    same = passage("A", 1)
    planner = planner_with({"s": [same, passage("A", 2)], "q": [same]})
    merged = planner._retrieve(["s", "q", "s", "  "])
    assert [(p.doc_id, p.page) for p in merged] == [("A", 1), ("A", 2)]


def test_explain_failure_names_the_reason():
    p1 = passage("03", 6, "Brokers shall not permit open APIs and shall whitelist a static IP.")
    p2 = passage("05", 11, "Trading members shall authenticate access through two factor authentication.")
    by_id = {"P1": p1, "P2": p2}
    assert "unknown passage id" in explain_failure({"passage": "P9", "quote": "anything long enough"}, by_id)
    assert "shorter than" in explain_failure({"passage": "P1", "quote": "short"}, by_id)
    assert "quote is in P2" in explain_failure({"passage": "P1", "quote": "two factor authentication"}, by_id)
    reason = explain_failure({"passage": "P1", "quote": "Brokers shall not permit closed APIs"}, by_id)
    assert "first 25 of" in reason and "closed apis" in reason

def test_excerpt_keeps_matching_sentences_verbatim():
    from compliance_planner.planner import excerpt, match_key

    page = ("General provisions apply to all members. " * 20
            + "A static IP can only be mapped to one client at a time. "
            + "Unrelated reporting timelines follow. " * 20)
    short = excerpt(page, ["static IP mapped to one client"], limit=200)
    assert "A static IP can only be mapped to one client at a time." in short
    assert len(short) <= 220
    for piece in short.split(" ... "):
        assert match_key(piece) in match_key(page)  # every excerpt sentence is real page text
