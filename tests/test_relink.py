from types import SimpleNamespace

from compliance_planner.planner import check_citation, verify

TEXT_A = "Brokers shall not permit open APIs and shall whitelist a static IP."
TEXT_B = "Trading members shall authenticate access through two factor authentication."


def passage(doc: str, page: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(doc_id=doc, page=page, text=text, status="in_force")


def draft(passage_id: str, quote: str) -> dict:
    claim = "Authenticate API access through two factor authentication; no open APIs; static IP whitelisted."
    return {"plan": [{"step": claim, "why": "", "citations": [{"passage": passage_id, "quote": quote}]}],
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


def test_quote_in_no_passage_still_fails_and_is_never_shown():
    passages = [passage("03", 6, TEXT_A), passage("11", 46, TEXT_B)]
    plan, _, _, check = verify(draft("P1", "brokers may allow open APIs for everyone"), passages)
    assert check.citations_failed == 1
    assert check.citations_relinked == 0
    shown = [c.quote for step in plan for c in step.citations]
    assert "brokers may allow open APIs for everyone" not in shown


def test_unsupported_claim_with_fabricated_quote_is_dropped():
    passages = [passage("03", 6, TEXT_A)]
    fake = {"plan": [{"step": "Clients receive a free trading terminal every quarter.", "why": "",
                      "citations": [{"passage": "P1", "quote": "every client gets a free terminal"}]}],
            "not_allowed": [], "open_questions": []}
    plan, _, _, check = verify(fake, passages)
    assert plan == [] and check.citations_failed == 1 and check.quotes_repaired == 0 and check.dropped_claims == 1

def test_wrapping_quote_marks_are_stripped():
    by_id = {"P1": passage("03", 6, TEXT_A)}
    for wrapped in ("'Brokers shall not permit open APIs'", "\u2018Brokers shall not permit open APIs\u2019",
                    "P1, 'Brokers shall not permit open APIs'"):
        citation = check_citation({"passage": "P1", "quote": wrapped}, by_id)
        assert citation is not None, wrapped
        assert citation.quote == "Brokers shall not permit open APIs"

def test_real_quote_that_does_not_back_the_claim_is_dropped_and_counted():
    passages = [passage("05", 15, "All registered retail algos are required to participate in mock/simulation on a monthly basis.")]
    unsupported = {"plan": [{"step": "Brokers must host every client algo on their own cloud servers.", "why": "",
                              "citations": [{"passage": "P1", "quote": "participate in mock/simulation on a monthly basis"}]}],
                   "not_allowed": [], "open_questions": []}
    plan, _, _, check = verify(unsupported, passages)
    assert plan == []
    assert check.citations_failed == 0          # the quote is real
    assert check.unsupported_claims == 1        # but it does not support the claim
    assert check.dropped_claims == 1


def test_restriction_needs_a_restricting_quote():
    from compliance_planner.planner import unsupported_reason

    permissive = "Clients may update their mapped static IP once a week through the broker portal."
    assert unsupported_reason("Updating the static IP more than weekly", permissive, "not_allowed") \
        == "claims a restriction but the quote states none"
    assert unsupported_reason("Clients must update the static IP weekly", permissive, "plan") \
        == "claim says must where the quote only says may"
    assert unsupported_reason("Clients may update the mapped static IP weekly", permissive, "plan") is None


SIP = passage("03", 2, "Clients must register a static IP with the broker before API access is enabled. "
                       "A static IP can only be mapped to one client at a time, except for one family.")
FAQ = passage("09", 3, "Retail clients may share one static IP within one family after a written request "
                       "to the broker, and the static IP stays mapped to that family.")


def test_miscopied_quote_is_repaired_from_the_same_page_and_counted():
    draft = {"plan": [{"step": "Map each static IP to only one client at a time.", "why": "",
                       "citations": [{"passage": "P1", "quote": "static IPs belong to exactly one client always"}]}],
             "not_allowed": [], "open_questions": []}
    plan, _, _, check = verify(draft, [SIP])
    assert check.citations_failed == 1 and check.quotes_repaired == 1
    assert plan[0].citations[0].quote == "A static IP can only be mapped to one client at a time, except for one family."


def test_supporting_sentence_from_another_sent_page_is_added():
    draft = {"plan": [{"step": "A static IP may be shared within one family after a written request to the broker.",
                       "why": "", "citations": [{"passage": "P1",
                                                  "quote": "A static IP can only be mapped to one client at a time, except for one family."}]}],
             "not_allowed": [], "open_questions": []}
    plan, _, _, check = verify(draft, [SIP, FAQ])
    assert check.citations_added == 1
    assert [c.page for c in plan[0].citations] == [2, 3]


def test_prohibition_written_as_plan_step_is_reported_as_not_allowed():
    rule = passage("16", 54, 'Immediate or Cancel ("IOC") and Market orders shall not be allowed to be placed using '
                             "algorithmic trading. Only limit orders shall be allowed.")
    draft = {"plan": [{"step": "Market and IOC orders shall not be allowed through algorithmic trading.",
                       "why": "Use limit orders instead.",
                       "citations": [{"passage": "P1", "quote": 'Market orders shall not be allowed to be placed using algorithmic trading'}]}],
             "not_allowed": [], "open_questions": []}
    plan, not_allowed, _, check = verify(draft, [rule])
    assert plan == [] and check.restrictions_moved == 1
    assert not_allowed[0].alternative == "Use limit orders instead."


def test_not_allowed_claim_is_checked_with_its_alternative():
    from compliance_planner.planner import verify
    from compliance_planner.retrieval import Passage
    page = Passage("05", 11, "System shall authenticate client access to API /Algo Provider through two factor authentication.", "in_force")
    draft = {"plan": [], "open_questions": [], "not_allowed": [{
        "what": "API logins to use only a password, with no second factor",
        "alternative": "System shall authenticate client access to API through two factor authentication",
        "citations": [{"passage": "P1", "quote": "System shall authenticate client access to API /Algo Provider through two factor authentication."}],
    }]}
    _, not_allowed, _, check = verify(draft, [page])
    assert len(not_allowed) == 1 and check.unsupported_claims == 0
