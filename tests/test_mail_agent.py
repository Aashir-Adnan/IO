"""The read-only mail question loop: Python seeds a search, the model may
search again or open emails (validated, only ids a search returned), and the
loop ends with the model's answer — or a forced answer at the step budget."""
import datetime as dt

from io_assistant.agent.types import AgentTurn, ToolCall
from io_assistant.mail.agent import MailQuestion
from io_assistant.mail.client import GmailClient, MailQuery
from tests.fake_gmail import FakeGmailService, message

TODAY = dt.date(2026, 12, 13)
OFFER = message("e1", frm="Marjo Virtanen <marjo@s3.example>", subject="Your contract",
                body="Your contract has been extended to June 2027.")
OLD = message("e2", frm="Marjo Virtanen <marjo@s3.example>", subject="Onboarding",
              body="Welcome aboard.")


def by_query(q, ms):
    if "employment" in q and "from:" in q:
        return []                                  # the narrow search misses
    return ms


def mq(fake_backend, svc, **kw):
    return MailQuestion(GmailClient(svc), fake_backend, today=TODAY, **kw)


def call(name, i="c1", **args):
    return ToolCall(id=i, name=name, args=args)


def test_the_model_opens_an_email_then_answers(fake_backend):
    svc = FakeGmailService([OFFER, OLD], matches=by_query)
    fake_backend.set_agent_turns([
        AgentTurn(text="", tool_calls=[call("read_mail", id="e1")]),
        AgentTurn(text="Marjo wrote that your contract is extended to June 2027."),
    ])
    out = mq(fake_backend, svc).answer("last update from Marjo regarding my employment",
                                       MailQuery(sender="Marjo", words=["my employment"]))
    assert out == "Marjo wrote that your contract is extended to June 2027."
    # Python seeded the search, falling back to the sender alone when the narrow one is empty
    assert svc.queries == ['from:Marjo "my employment"', "from:Marjo"]
    first = fake_backend.last_agent_messages[1]["content"]
    assert "Your contract" in first and "e1" in first
    tool_msgs = [m for m in fake_backend.last_agent_messages if m["role"] == "tool"]
    assert "extended to June 2027" in tool_msgs[0]["content"]
    assert svc.get_formats.count("full") == 1


def test_only_ids_from_a_search_can_be_opened(fake_backend):
    svc = FakeGmailService([OFFER])
    fake_backend.set_agent_turns([
        AgentTurn(text="", tool_calls=[call("read_mail", id="secret-id")]),
        AgentTurn(text="done"),
    ])
    mq(fake_backend, svc).answer("q", MailQuery(sender="Marjo"))
    tool = [m for m in fake_backend.last_agent_messages if m["role"] == "tool"][0]
    assert "error" in tool["content"] and "full" not in svc.get_formats


def test_the_model_can_search_with_validated_fields(fake_backend):
    svc = FakeGmailService([OFFER])
    fake_backend.set_agent_turns([
        AgentTurn(text="", tool_calls=[call("search_mail", sender="s3.example", words="contract", days=30)]),
        AgentTurn(text="ok"),
    ])
    mq(fake_backend, svc).answer("q", MailQuery())
    assert svc.queries[-1] == "from:s3.example contract after:2026/11/13"


def test_budget_forces_an_answer_without_tools(fake_backend):
    svc = FakeGmailService([OFFER])
    loop = [AgentTurn(text="", tool_calls=[call("search_mail", i=f"c{n}", words=f"w{n}")]) for n in range(10)]
    fake_backend.set_agent_turns(loop[:3] + [AgentTurn(text="Best I can tell: extended.")])
    out = mq(fake_backend, svc, max_steps=3).answer("q", MailQuery(sender="Marjo"))
    assert out == "Best I can tell: extended."
    assert fake_backend.last_agent_tools == []


def test_no_mail_found_is_a_template_not_a_guess(fake_backend):
    svc = FakeGmailService([])
    fake_backend.set_agent_turns([AgentTurn(text="Your contract was extended.")])   # invented
    out = mq(fake_backend, svc).answer("q", MailQuery(sender="Marjo", words=["employment"]))
    assert out == "I couldn't find any email that answers that."


def test_a_gmail_error_inside_the_loop_goes_back_to_the_model(fake_backend):
    class Flaky(FakeGmailService):
        n = 0

        def users(self):
            self.n += 1
            if self.n > 2:                            # seed list + get ok, later calls fail
                self.fail = OSError("rate limited")
            return super().users()
    svc = Flaky([OFFER])
    fake_backend.set_agent_turns([AgentTurn(text="", tool_calls=[call("read_mail", id="e1")]),
                                  AgentTurn(text="Couldn't open it.")])
    assert mq(fake_backend, svc).answer("q", MailQuery(sender="Marjo")) == "Couldn't open it."
    tool = [m for m in fake_backend.last_agent_messages if m["role"] == "tool"][0]
    assert "rate limited" in tool["content"]
