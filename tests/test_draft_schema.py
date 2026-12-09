from types import SimpleNamespace

from compliance_planner.planner import check_citation, draft_schema, passage_ids

TEXT = "The broker shall register every algo with the exchange before it is used by any client."


def _passage_enum(schema: dict, section: str) -> list[str]:
    props = schema["json_schema"]["schema"]["properties"]
    return props[section]["items"]["properties"]["citations"]["items"]["properties"]["passage"]["enum"]


def test_enum_matches_passages_sent():
    schema = draft_schema(3)
    assert _passage_enum(schema, "plan") == ["P1", "P2", "P3"]
    assert _passage_enum(schema, "not_allowed") == ["P1", "P2", "P3"]


def test_enum_changes_with_count():
    assert _passage_enum(draft_schema(1), "plan") == ["P1"]
    assert passage_ids(6)[-1] == "P6"


def test_bracketed_or_lowercase_id_is_accepted():
    passage = SimpleNamespace(doc_id="05", page=9, text=TEXT)
    citation = check_citation({"passage": "[p1]", "quote": "register every algo with the exchange"}, {"P1": passage})
    assert citation is not None
    assert citation.page == 9


def test_passage_text_in_id_field_is_rejected():
    passage = SimpleNamespace(doc_id="05", page=9, text=TEXT)
    citation = check_citation({"passage": TEXT, "quote": "register every algo with the exchange"}, {"P1": passage})
    assert citation is None