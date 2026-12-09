from types import SimpleNamespace

from compliance_planner.planner import check_citation, verify

TEXT_A = "Brokers shall not permit open APIs and shall whitelist a static IP."
TEXT_B = "Trading members shall authenticate access through two factor authentication."


def passage(doc: str, page: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(doc_id=doc, page=page, text=text, status="in_force")


def draft(passage_id: str, quote: str) -> dict:
    return {"plan": [{"step": "s", "why": "w", "citations": [{"passage": passage_id, "quote": quote}]}],
            "not_allowed": [], "open_questions": []}


def test_leading_passage_id_is_stripped_from_quote():
    by_id = {"P1": passage("03", 6, TEXT_A)}
    citation = check_citation({"passage": "P1", "quote": "P1, Brokers shall not permit open APIs"}, by_id)
    assert citation is not None
    assert citation.quote == "Brokers shall not permit open APIs"


def test_quote_in_other_passage_is_relinked_and_counted():
    passages = [passage("03", 6, TEXT_A), passage("11", 46, TEXT_B)]
    plan, _, _, check = verify(draft("P1", "authenticate access through two factor authentication"), passages)
    assert check.citations_relinked == 1
    assert check.citations_failed == 0
    assert plan[0].citations[0].document == "11.pdf"
    assert plan[0].citations[0].page == 46


def test_quote_in_no_passage_still_fails():
    passages = [passage("03", 6, TEXT_A), passage("11", 46, TEXT_B)]
    plan, _, _, check = verify(draft("P1", "brokers may allow open APIs for everyone"), passages)
    assert plan == []
    assert check.citations_failed == 1
    assert check.citations_relinked == 0

def test_wrapping_quote_marks_are_stripped():
    by_id = {"P1": passage("03", 6, TEXT_A)}
    for wrapped in ("'Brokers shall not permit open APIs'", "\u2018Brokers shall not permit open APIs\u2019",
                    "P1, 'Brokers shall not permit open APIs'"):
        citation = check_citation({"passage": "P1", "quote": wrapped}, by_id)
        assert citation is not None, wrapped
        assert citation.quote == "Brokers shall not permit open APIs"