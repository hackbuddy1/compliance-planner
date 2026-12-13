"""Two verifier guards added after review feedback:
1. A cited general rule followed by a "However ..." exception gets the exception added
   (Example 1: tech-savvy clients host their algo at their own end, not on broker servers).
2. An answer with not_allowed items but an empty plan asks the draft model once more for the
   steps that reach the compliant alternative (Example 3: fintech with a shared API key).
"""
import json

from compliance_planner.llm.base import LLMResponse
from compliance_planner.planner import Planner, following_exception, verify
from compliance_planner.retrieval import Hit, Passage

HOSTING = (
    "As per Exchange Circular (Annexure I, Para 14), it is mandated that \"all the strategies shall be run "
    "on the brokers servers. The order messages shall be originated from brokers server.\" This requirement "
    "is central to ensuring the broker's control over risk management and data confidentiality. However, "
    "Tech Savvy client is required to host the Algo using a static IP at their end where Algo logic resides "
    "instead of hosting the Algo on Trading Member's cloud server.\" Post April 1, 2026 the framework applies."
)
API_KEYS = (
    "Brokers shall ensure that open APIs are not permitted, and access is being provided only through a "
    "unique client specific API key and static IP whitelisted by the broker. Clients must provide the "
    "stockbroker with a static IP address which will be mapped to the API keys."
)
PROMPTS = {"query": "q", "draft": "d"}


class FixedRetriever:
    def __init__(self, passages):
        self.passages = passages

    def search(self, query, k=5):
        return [Hit(p, 30.0) for p in self.passages[:k]]


class ReplyClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.users = []
        self.model_id = "fake"

    async def complete(self, system, user, max_tokens=1024, response_format=None):
        self.users.append(user)
        text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return LLMResponse(text=text, model_id="fake", input_tokens=10, output_tokens=5,
                           cost_usd=0.001, latency_ms=1.0)


def test_following_exception_finds_however_sentence():
    page = Passage("12_NSE_2026-11-20_Static-IP-Undertaking", 1, HOSTING, "in_force")
    found = following_exception(page, "all the strategies shall be run on the brokers servers.")
    assert found.startswith("However, Tech Savvy client is required to host the Algo")
    assert "at their end" in found


def test_no_exception_when_none_follows():
    page = Passage("03_x", 2, API_KEYS, "in_force")
    assert following_exception(page, "open APIs are not permitted") is None


def test_step_citing_general_rule_gets_the_exception():
    page = Passage("12_NSE_2026-11-20_Static-IP-Undertaking", 1, HOSTING, "in_force")
    draft = {"plan": [{"step": "All strategies shall be run on the brokers servers.",
                       "why": "Hosting rule for strategies run on brokers servers.",
                       "citations": [{"passage": "P1",
                                      "quote": "all the strategies shall be run on the brokers servers."}]}],
             "not_allowed": [], "open_questions": []}
    plan, _, _, check = verify(draft, [page])
    assert "Exception: However, Tech Savvy client" in plan[0].step
    assert any("at their end" in c.quote for c in plan[0].citations)
    assert check.exceptions_added == 1


async def test_empty_plan_next_to_not_allowed_is_drafted_again():
    page = Passage("03_NSE_2025-05-05_Implementation-Standards", 6, API_KEYS, "in_force")
    first = {"plan": [], "not_allowed": [{
        "what": "One shared API key for all users of the app.",
        "alternative": "Access only through a unique client specific API key and static IP whitelisted by the broker.",
        "citations": [{"passage": "P1", "quote": "open APIs are not permitted, and access is being provided only "
                                                 "through a unique client specific API key and static IP whitelisted by the broker."}]}],
        "open_questions": []}
    second = {"plan": [{"step": "Give each client a unique API key mapped to the static IP the client provides.",
                        "why": "Clients must provide a static IP mapped to the API keys.",
                        "citations": [{"passage": "P1", "quote": "Clients must provide the stockbroker with a static IP "
                                                                 "address which will be mapped to the API keys."}]}],
              "not_allowed": first["not_allowed"], "open_questions": []}
    client = ReplyClient([json.dumps({"in_scope": True, "queries": ["shared api key"]}),
                          json.dumps(first), json.dumps(second)])
    planner = Planner({"query": client, "draft": client}, FixedRetriever([page]), prompts=PROMPTS)

    result = await planner.plan("A fintech app wants one shared API key for all its users.")

    assert len(result.plan) == 1 and result.plan[0].citations
    assert len(result.not_allowed) == 1
    assert result.verification.plan_follow_up
    assert "Its plan was empty" in client.users[-1]
    assert len(result.usage.models) == 3  # query, draft, follow-up draft


async def test_no_follow_up_when_plan_is_present():
    page = Passage("03_x", 6, API_KEYS, "in_force")
    draft = {"plan": [{"step": "Map each client API key to a static IP.", "why": "Clients must provide a static IP mapped to the API keys.",
                       "citations": [{"passage": "P1", "quote": "Clients must provide the stockbroker with a static IP "
                                                                "address which will be mapped to the API keys."}]}],
             "not_allowed": [], "open_questions": []}
    client = ReplyClient([json.dumps({"in_scope": True, "queries": ["api key"]}), json.dumps(draft)])
    planner = Planner({"query": client, "draft": client}, FixedRetriever([page]), prompts=PROMPTS)
    result = await planner.plan("A broker gives clients API keys.")
    assert not result.verification.plan_follow_up
    assert len(result.usage.models) == 2


def test_claim_with_wrong_citation_is_rescued_by_a_rule_on_another_sent_page():
    checklist = Passage("16_SEBI_2026-06_Trading-Software-and-2FA", 179,
                        "Authentication Capability - Whether the system authenticates user credentials by means "
                        "of a password before allowing the user to login.", "in_force")
    rule = Passage("05_NSE_2025-07-22_Annexure-I_Operational-Modalities", 11,
                   "System shall authenticate client access to API /Algo Provider through two factor authentication.",
                   "in_force")
    draft = {"plan": [], "open_questions": [], "not_allowed": [{
        "what": "Allowing API logins with only a password and no second factor",
        "alternative": "Authenticate client access to the API through two factor authentication",
        "citations": [{"passage": "P1", "quote": "Whether the system authenticates user credentials by means of a "
                                                 "password before allowing the user to login."}]}]}
    _, not_allowed, _, check = verify(draft, [checklist, rule])
    assert len(not_allowed) == 1
    assert not_allowed[0].citations[0].page == 11
    assert check.claims_rescued == 1 and check.unsupported_claims == 1  # still counted against the model


CHECKLIST = [{"label": "Login security", "applies_when": [["api"], ["client", "user"]],
              "covered_by": ["two factor", "2fa"], "query": "authenticate client access two factor",
              "must_contain": ["two factor"]}]
TWO_FA = Passage("05_NSE_2025-07-22_Annexure-I_Operational-Modalities", 11,
                 "System shall authenticate client access to API /Algo Provider through two factor authentication.",
                 "in_force")
FAQ = Passage("09_NSE_2025-11-03_Retail-Algo-FAQ", 2,
              "Clients should always log in to the broker API using two factor authentication when trading.", "non_binding")


def test_checklist_adds_missing_point_verbatim_from_in_force_document():
    from compliance_planner.planner import checklist_steps
    steps = checklist_steps("A broker lets clients use its API.", "static ip api key", CHECKLIST,
                            FixedRetriever([FAQ, TWO_FA]))
    assert len(steps) == 1
    assert steps[0].citations[0].page == 11  # the non-binding FAQ is never used
    assert steps[0].citations[0].quote in TWO_FA.text


def test_checklist_skips_covered_points_and_unrelated_scenarios():
    from compliance_planner.planner import checklist_steps
    retriever = FixedRetriever([TWO_FA])
    assert checklist_steps("A broker lets clients use its API.", "uses two-factor login", CHECKLIST, retriever) == []
    assert checklist_steps("A research analyst publishes a report.", "", CHECKLIST, retriever) == []
