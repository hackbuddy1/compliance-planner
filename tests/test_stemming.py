from compliance_planner.retrieval import BM25Retriever, Passage, stem, tokenize


def test_word_forms_share_a_stem():
    assert stem("directly") == stem("direct")
    assert stem("orders") == stem("order")
    assert stem("api") == "api"  # short words are left alone


def test_scenario_wording_finds_rulebook_wording():
    pages = [
        Passage("08", 1, "Client Direct API facility provided by the trading member", "in_force"),
        Passage("05", 3, "Static IP whitelisted by the broker for retail users", "in_force"),
        Passage("11", 9, "Vendor empanelment for software used in trading", "in_force"),
    ]
    hits = BM25Retriever(pages).search("client who uses the API directly", k=1)
    assert hits[0].passage.doc_id == "08"


def test_tokenize_applies_the_stem():
    assert tokenize("Orders identified directly") == [stem("orders"), stem("identified"), stem("directly")]
