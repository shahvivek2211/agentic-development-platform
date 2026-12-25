import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from inbox_agent.agent import InboxAgent
from inbox_agent.config import Settings
from inbox_agent.drafter import Drafter, parse_decision
from inbox_agent.models import DraftStatus, InboundEmail, InboundItem
from inbox_agent.sources.outlook import DraftNotFound
from inbox_agent.store import SqliteStore
from inbox_agent.triage import Triager, parse_triage

PROMPTS = Path(__file__).parent.parent / "prompts"


class FakeLLM:
    def __init__(self, reply):
        self.reply, self.last_user = reply, ""

    def complete(self, system, user):
        assert "Output format" in system
        self.last_user = user
        return self.reply


class FakeOutlook:
    def __init__(self, emails):
        self.emails, self.drafts, self.sent, self.deleted = emails, {}, [], []

    def fetch_new(self, mailbox, limit, is_processed=None):
        return [e for e in self.emails if e.account == mailbox]

    def create_reply_draft(self, mailbox, message_id, body):
        self.drafts[f"d-{message_id}"] = body
        return f"d-{message_id}"

    def send_draft(self, mailbox, draft_id):
        if draft_id not in self.drafts:
            raise DraftNotFound(draft_id)
        self.sent.append(draft_id)

    def delete_draft(self, mailbox, draft_id):
        self.deleted.append(draft_id)


def _email(mid="m1"):
    return InboundEmail(
        source="outlook", account="me@co.com", message_id=mid, thread_id="t1",
        sender_name="Ann", sender_email="ann@client.com", subject="Pricing?",
        body_text="Hi, what does the pro plan cost?", received_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None, outlook_mailboxes="me@co.com", hubspot_enabled=False,
        sqlite_path=tmp_path / "t.db", prompts_dir=PROMPTS,
        allowed_sender_domains="",  # no domain filter here; the filter has its own tests below
    )


class FakeFactory:
    """Agentic Development Platform's intake endpoint."""

    def __init__(self, down=False):
        self.pushed, self.down = [], down

    def push(self, item):
        if self.down:
            raise RuntimeError("Agentic Development Platform is not reachable: connection refused")
        self.pushed.append(item)
        return {"id": f"REQ-{len(self.pushed)}" if item.category == "request" else f"MSG-{len(self.pushed)}"}


REQUEST = json.dumps({"category": "request", "type": "feature", "title": "Pricing page", "summary": "Ann asks for a pricing page.",
                      "confidence": "high", "reason": "new capability", "question": ""})
MESSAGE = json.dumps({"category": "message", "type": "", "title": "Pricing question", "summary": "Ann asks what the pro plan costs.",
                      "confidence": "high", "reason": "a question", "question": ""})
IGNORE = '{"category":"ignore","title":"Newsletter","reason":"newsletter","confidence":"high"}'


def make_agent(settings, triage_reply, emails, draft_reply=None, hubspot=None, factory=None):
    outlook = FakeOutlook(emails)
    agent = InboxAgent(
        settings, store=SqliteStore(settings.sqlite_path), triager=Triager(FakeLLM(triage_reply), PROMPTS),
        drafter=Drafter(FakeLLM(draft_reply or DRAFT), PROMPTS), outlook=outlook, hubspot=hubspot,
        factory=factory or FakeFactory(), sources=[],
    )
    if hubspot is None:
        agent.hubspot = None
    return agent, outlook


DRAFT = '{"action":"draft","reason":"pricing question","priority":"normal","subject":"Re: Pricing?","body":"Hi Ann,\\n\\nIt is $X.\\n\\nAlex"}'


def test_parse_decision_handles_fences_and_garbage():
    assert parse_decision("```json\n" + DRAFT + "\n```").action == "draft"
    assert parse_decision("not json").action == "skip"
    assert parse_decision('{"action":"draft","body":""}').action == "skip"


def test_run_sorts_and_pushes_but_never_drafts_or_sends(settings):
    """HARD RULE: run_once only reads, sorts, stores and pushes. No draft, no send."""
    agent, outlook = make_agent(settings, MESSAGE, [_email()])
    r = agent.run_once()
    assert (r.fetched, r.messages, r.pushed, r.errors) == (1, 1, 1, [])
    assert outlook.drafts == {} and outlook.sent == []  # nothing drafted, nothing sent
    assert agent.store.list_drafts(None) == []
    item = agent.store.list_items()[0]
    assert item.category == "message" and item.factory_id == "MSG-1" and item.pushed_at
    assert agent._factory.pushed[0].text == "Hi, what does the pro plan cost?"
    assert agent.run_once().fetched == 0  # read only once


def test_request_carries_the_suggested_type(settings):
    agent, _ = make_agent(settings, REQUEST, [_email()])
    agent.run_once()
    item = agent.store.list_items()[0]
    assert (item.category, item.suggested_type, item.title, item.factory_id) == ("request", "feature", "Pricing page", "REQ-1")


def test_draft_only_when_a_human_asks_then_approve_and_reject(settings):
    agent, outlook = make_agent(settings, MESSAGE, [_email("m1"), _email("m2")])
    agent.run_once()
    a_item, b_item = agent.store.list_items()
    a = agent.draft_reply(a_item.id, "Say it is $10 per user.", "Alex")
    assert a.status == DraftStatus.PENDING and "Requested by Alex" in a.reason and outlook.sent == []
    assert "Say it is $10 per user." in agent.drafter.llm.last_user
    with pytest.raises(ValueError):
        agent.draft_reply(a_item.id)  # one open draft per email
    b = agent.draft_reply(b_item.id)
    assert agent.approve(a.id).status == DraftStatus.APPROVED_SENT
    assert agent.reject(b.id).status == DraftStatus.REJECTED
    assert len(outlook.sent) == 1 and len(outlook.deleted) == 1
    with pytest.raises(ValueError):
        agent.approve(a.id)  # cannot send twice


def test_draft_refused_for_teams_items_dry_run_and_model_skip(settings):
    agent, _ = make_agent(settings, MESSAGE, [_email()], draft_reply='{"action":"skip","reason":"no reply needed"}')
    teams = InboundItem(source="teams_chat", source_key="teams_chat:c:1", title="Chat", text="hi", category="request")
    agent.store.add_item(teams)
    with pytest.raises(ValueError, match="only draft replies to emails"):
        agent.draft_reply(teams.id)
    agent.run_once()
    email_item = next(i for i in agent.store.list_items() if i.is_email)
    with pytest.raises(ValueError, match="did not write a draft"):
        agent.draft_reply(email_item.id)
    settings.dry_run = True
    with pytest.raises(ValueError, match="DRY_RUN"):
        agent.draft_reply(email_item.id)


def test_approve_when_user_already_sent_in_outlook(settings):
    agent, outlook = make_agent(settings, MESSAGE, [_email()])
    agent.run_once()
    d = agent.draft_reply(agent.store.list_items()[0].id)
    outlook.drafts.clear()
    assert agent.approve(d.id).status == DraftStatus.SENT_MANUALLY


def test_ignored_items_are_marked_read_but_not_kept_or_pushed(settings):
    agent, outlook = make_agent(settings, IGNORE, [_email()])
    r = agent.run_once()
    assert (r.ignored, r.pushed) == (1, 0) and agent.store.list_items() == [] and outlook.drafts == {}
    assert agent.store.is_processed(_email().dedupe_key)


def test_azure_devops_pull_requests_are_ignored_even_if_the_model_says_request(settings):
    pr = InboundEmail(
        source="outlook", account="me@co.com", message_id="ado1", thread_id="t9", sender_name="Azure DevOps",
        sender_email="azuredevops@microsoft.com", subject="Pull Request 412 - Add FORM export: approval needed",
        body_text="You were added as a reviewer. https://dev.azure.com/platform/Product/_git/web/pullrequest/412",
        received_at=datetime.now(timezone.utc),
    )
    factory = FakeFactory()
    agent, outlook = make_agent(settings, REQUEST, [pr], factory=factory)
    r = agent.run_once()
    assert (r.requests, r.ignored, r.pushed) == (0, 1, 0) and factory.pushed == [] and outlook.drafts == {}
    assert agent.store.is_processed(pr.dedupe_key)
    teams_post = InboundItem(source="teams_channel", source_key="c1:m1", title="PR 412 approval needed", text="Approve in ADO",
                             sender_name="Azure DevOps")
    assert agent.triager.classify(teams_post).category == "ignore"
    person = InboundItem(source="teams_channel", source_key="c1:m2", title="x", text="Please build X", sender_name="Ann")
    assert agent.triager.classify(person).category == "request"  # people still go to the model


def test_items_wait_when_agentic_development_platform_is_down(settings):
    factory = FakeFactory(down=True)
    agent, _ = make_agent(settings, REQUEST, [_email()], factory=factory)
    r = agent.run_once()
    assert r.pushed == 0 and "not reachable" in r.errors[0]
    item = agent.store.list_items()[0]
    assert not item.pushed_at and "not reachable" in item.push_error
    factory.down = False
    assert agent.run_once().pushed == 1  # pushed on the next run
    assert agent.store.list_items(unpushed_only=True) == []


def test_triage_parser_is_safe():
    assert parse_triage("garbage", email=True).category == "message"  # a human sorts it
    assert parse_triage("garbage", email=False).category == "request"
    t = parse_triage('{"category":"message","title":"x"}', email=False)  # Teams can't be a message
    assert t.category == "request" and t.type == "feature"
    t = parse_triage('{"category":"request","type":"bug","confidence":"low","question":"Designed behavior?"}', email=True)
    assert (t.type, t.confidence, t.question) == ("bug", "low", "Designed behavior?")

def test_triage_accepts_data_as_a_request_type_for_dita():
    t = parse_triage('{"category":"request","type":"data","title":"Suppliers without a country","confidence":"high"}', email=True)
    assert (t.category, t.type) == ("request", "data")
    assert parse_triage('{"category":"request","type":"banana"}', email=True).type == "feature"  # unknown still falls back
    assert parse_triage('{"category":"message","type":"data"}', email=True).type == ""  # only requests carry a type
    from inbox_agent.factory import intake_payload
    from inbox_agent.models import InboundItem
    item = InboundItem(source="outlook", source_key="k", title="x", text="y")
    item.apply(t)
    assert intake_payload(item)["suggested_type"] == "data"


def test_triage_prompt_tells_the_model_about_the_data_type():
    triager = Triager(FakeLLM("{}"), PROMPTS)
    assert '"data"' in triager.system and "**data**" in triager.system
    assert "feature|change|bug|data" in triager.extract_system



def test_outlook_fetch_pages_past_processed_mail(settings):
    import httpx

    from inbox_agent.sources.outlook import OutlookClient

    def msg(i):
        return {
            "id": f"m{i}", "conversationId": "c", "subject": "s", "isDraft": False,
            "from": {"emailAddress": {"name": "X", "address": "x@client.com"}},
            "toRecipients": [], "receivedDateTime": "2026-11-18T10:00:00Z", "body": {"content": "hi"},
        }

    next_link = "https://graph.microsoft.com/v1.0/users/me@co.com/mailFolders/inbox/messages?$skip=2"
    pages = {
        "first": {"value": [msg(1), msg(2)], "@odata.nextLink": next_link},
        "second": {"value": [msg(3), msg(4)]},
    }

    def handler(request):
        return httpx.Response(200, json=pages["second" if "skip" in str(request.url) else "first"])

    client = OutlookClient(settings, http=httpx.Client(transport=httpx.MockTransport(handler)))
    client._token = lambda: "t"
    done = {"outlook:me@co.com:m1", "outlook:me@co.com:m2"}
    got = client.fetch_new("me@co.com", 2, is_processed=lambda k: k in done)
    assert [e.message_id for e in got] == ["m3", "m4"]


def _azure_llm(create):
    from types import SimpleNamespace

    from inbox_agent.llm import AzureOpenAILLM

    llm = object.__new__(AzureOpenAILLM)
    llm.deployment, llm.max_tokens = "dep", 100
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return llm


def _azure_reply(text, finish="stop"):
    from types import SimpleNamespace

    return SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=text))])


def _bad_request(msg):
    import httpx2
    from openai import BadRequestError

    resp = httpx2.Response(400, request=httpx2.Request("POST", "https://x/chat/completions"))
    return BadRequestError(msg, response=resp, body=None)


def test_azure_uses_max_completion_tokens_and_falls_back():
    calls = []

    def new_model(**kw):
        calls.append(kw)
        return _azure_reply("ok")

    assert _azure_llm(new_model).complete("s", "u") == "ok"
    assert "max_completion_tokens" in calls[0] and "max_tokens" not in calls[0]

    calls.clear()

    def old_model(**kw):
        calls.append(kw)
        if "max_completion_tokens" in kw:
            raise _bad_request("Unsupported parameter: 'max_completion_tokens'")
        return _azure_reply("ok")

    assert _azure_llm(old_model).complete("s", "u") == "ok"
    assert "max_tokens" in calls[1]


def test_truncated_reply_is_an_error_not_a_skip(settings):
    from inbox_agent.llm import LLMTruncated

    with pytest.raises(LLMTruncated):
        _azure_llm(lambda **kw: _azure_reply("", finish="length")).complete("s", "u")

    class TruncatingLLM:
        def complete(self, system, user):
            raise LLMTruncated("cut off")

    outlook = FakeOutlook([_email()])
    store = SqliteStore(settings.sqlite_path)
    agent = InboxAgent(settings, store=store, triager=Triager(TruncatingLLM(), PROMPTS), outlook=outlook, hubspot=None,
                       factory=FakeFactory(), sources=[])
    r = agent.run_once()
    assert len(r.errors) == 1 and r.ignored == 0
    assert not store.is_processed(_email().dedupe_key)  # read again next run


class FakeHubSpot:
    def __init__(self, emails):
        self.emails, self.comments, self.sent, self.lookups = emails, [], [], []

    def fetch_new(self, limit, is_processed=None):
        return list(self.emails)

    def contact_context(self, email):
        self.lookups.append(email)
        return "HubSpot contact: company=Example Company"

    def post_internal_comment(self, thread_id, text):
        self.comments.append((thread_id, text))

    def send_reply(self, thread_id, to_email, subject, body, extra):
        self.sent.append((thread_id, to_email))


def _hs_email(mid="h1"):
    return InboundEmail(
        source="hubspot", account="457330157", message_id=mid, thread_id="th-1",
        sender_name="Bal", sender_email="bal@example.com", subject="Role access",
        body_text="I cannot access Product.", received_at=datetime.now(timezone.utc),
        extra={"sender_actor_id": "V-1", "channel_id": "1002", "channel_account_id": "9"},
    )


def test_outlook_and_hubspot_together(settings):
    outlook, hubspot = FakeOutlook([_email("m1")]), FakeHubSpot([_hs_email("h1")])
    agent, _ = make_agent(settings, MESSAGE, [], hubspot=hubspot)
    agent.outlook = outlook
    r = agent.run_once()
    assert (r.fetched, r.messages, r.pushed, r.errors) == (2, 2, 2, [])
    assert outlook.drafts == {} and hubspot.comments == [] and outlook.sent == [] and hubspot.sent == []
    assert sorted(hubspot.lookups) == ["ann@client.com", "bal@example.com"]  # CRM context for sorting
    assert agent.run_once().fetched == 0  # both remembered

    items = {i.source: i for i in agent.store.list_items()}
    hd = agent.draft_reply(items["hubspot"].id, requested_by="Alex")
    od = agent.draft_reply(items["outlook"].id, requested_by="Alex")
    assert len(hubspot.comments) == 1 and list(outlook.drafts) == ["d-m1"]  # each on its own channel
    agent.approve(hd.id)
    assert hubspot.sent == [("th-1", "bal@example.com")] and outlook.sent == []
    agent.approve(od.id)
    assert outlook.sent == ["d-m1"] and len(hubspot.sent) == 1


def test_one_source_failing_does_not_stop_the_other(settings):
    class BrokenOutlook(FakeOutlook):
        def fetch_new(self, *a, **kw):
            raise RuntimeError("Not signed in to Microsoft")

    agent, _ = make_agent(settings, MESSAGE, [], hubspot=FakeHubSpot([_hs_email()]))
    agent.outlook = BrokenOutlook([])
    r = agent.run_once()
    assert r.messages == 1 and r.pushed == 1
    assert len(r.errors) == 1 and "Not signed in" in r.errors[0]


def _both_agent(settings, outlook_emails, hubspot_emails, triage=MESSAGE):
    hubspot = FakeHubSpot(hubspot_emails)
    agent, outlook = make_agent(settings, triage, outlook_emails, hubspot=hubspot)
    return agent, outlook, hubspot


def _copy_on_hubspot(email, minutes_later=3, subject=None):
    from datetime import timedelta

    hs = _hs_email("h-copy")
    hs.sender_email, hs.subject = email.sender_email, subject or email.subject
    hs.received_at = email.received_at + timedelta(minutes=minutes_later)
    return hs


def test_same_email_on_both_channels_is_read_once(settings):
    o = _email("m1")
    agent, outlook, hubspot = _both_agent(settings, [o], [_copy_on_hubspot(o, subject="RE: Pricing?")])
    r = agent.run_once()
    assert (r.messages, r.ignored, r.pushed) == (1, 1, 1)
    assert len(agent.store.list_items()) == 1


def test_copy_arriving_in_a_later_run_is_still_skipped(settings):
    o = _email("m1")
    agent, outlook, hubspot = _both_agent(settings, [o], [])
    agent.run_once()
    hubspot.emails = [_copy_on_hubspot(o, minutes_later=8)]
    r = agent.run_once()
    assert (r.messages, r.ignored) == (0, 1)


def test_dry_run_stores_and_pushes_nothing(settings):
    settings.dry_run = True
    o = _email("m1")
    agent, outlook, hubspot = _both_agent(settings, [o], [_copy_on_hubspot(o)])
    r = agent.run_once()
    assert (r.messages, r.ignored, r.pushed) == (1, 1, 0)
    assert agent.store.list_items() == [] and agent._factory.pushed == []
    assert not agent.store.is_processed(o.dedupe_key)


def test_not_duplicates_different_subject_or_same_channel_followup(settings):
    from datetime import timedelta

    o1 = _email("m1")
    o2 = _email("m2")  # follow-up on the same channel, same subject, 2 minutes later
    o2.received_at = o1.received_at + timedelta(minutes=2)
    other_subject = _copy_on_hubspot(o1, subject="Something else")
    far_later = _copy_on_hubspot(o1, minutes_later=90)
    far_later.message_id = "h-later"
    agent, outlook, hubspot = _both_agent(settings, [o1, o2], [other_subject, far_later])
    r = agent.run_once()
    assert (r.messages, r.ignored) == (4, 0)


def test_busy_outlook_does_not_crowd_out_hubspot(settings):
    settings.max_emails_per_run = 5
    agent, outlook, hubspot = _both_agent(settings, [_email(f"m{i}") for i in range(30)], [_hs_email("h1")])
    hubspot.emails[0].subject = "Different subject"  # not a duplicate of the Outlook mail
    r = agent.run_once()
    assert r.fetched == 5 and any(i.source == "hubspot" for i in agent.store.list_items())


# ----------------------------------------------------------------------------- Teams, meetings, Excel
class ScriptedLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, user):
        self.calls.append((system, user))
        return self.replies.pop(0)


class FakeSource:
    def __init__(self, items):
        self.items = items

    def fetch(self, is_seen):
        return [i for i in self.items if not is_seen(i.source_key)]


def test_teams_meetings_and_excel_become_requests_only(settings):
    import json as _json

    chat = InboundItem(source="teams_chat", source_key="teams_chat:c1:m2", title="Chat with Sam", text="Sam: can we export FORM to Excel?",
                       sender_name="Sam", extra={"seen_keys": ["teams_chat:c1:m1", "teams_chat:c1:m2"]})
    smalltalk = InboundItem(source="teams_channel", source_key="teams_channel:t:c:9", title="Lunch?", text="lunch at 1?")
    meeting = InboundItem(source="meeting", source_key="meeting:mt:tr", title="Meeting 2026-11-26", text="Sam: PDF invoices please\nRaj: dark mode",
                          sender_name="org@platform.example", extra={"needs_extraction": True})
    asks = {"asks": [{"title": "PDF invoices", "ask": "Export invoices as PDF", "requester": "Sam", "type": "feature"},
                     {"title": "Dark mode", "ask": "Add dark mode", "requester": "Raj", "type": "change"}]}
    llm = ScriptedLLM(REQUEST, IGNORE, _json.dumps(asks))
    agent = InboxAgent(settings, store=SqliteStore(settings.sqlite_path), triager=Triager(llm, PROMPTS), outlook=FakeOutlook([]),
                       hubspot=None, factory=FakeFactory(), sources=[FakeSource([chat, smalltalk, meeting])])
    agent.hubspot = None
    r = agent.run_once()
    assert (r.requests, r.ignored, r.messages, r.pushed) == (3, 1, 0, 3)
    items = {i.title: i for i in agent.store.list_items()}
    assert items["Dark mode"].suggested_type == "change" and items["Dark mode"].sender_name == "Raj"
    assert "Allowed categories here: request or ignore" in llm.calls[0][1]  # Teams is never a 'message'
    for key in ("teams_chat:c1:m1", "teams_chat:c1:m2", "teams_channel:t:c:9", "meeting:mt:tr"):
        assert agent.store.is_processed(key)
    assert agent.run_once().fetched == 0


def test_chat_source_reads_new_messages_of_a_chat_together(settings):
    from inbox_agent.sources.teams import ChatSource

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def msg(i, who, text):
        return {"id": f"m{i}", "messageType": "message", "createdDateTime": now, "from": {"user": {"displayName": who}},
                "body": {"content": f"<p>{text}</p>"}}

    class FakeGraph:
        def get_all(self, path, params=None, max_pages=10):
            assert path == "/me/chats"
            return [{"id": "c1", "chatType": "oneOnOne", "lastMessagePreview": {"createdDateTime": now}}]

        def get_json(self, path, params=None):
            system = {"id": "s", "messageType": "systemEventMessage"}
            return {"value": [msg(2, "Sam", "to Excel please"), msg(1, "Sam", "Can we export FORM?"), system]}

    items = ChatSource(settings, FakeGraph()).fetch(lambda k: k == "teams_chat:c1:m0")
    assert len(items) == 1
    it = items[0]
    assert it.text == "Sam: Can we export FORM?\nSam: to Excel please" and it.title == "Chat with Sam"
    assert it.extra["seen_keys"] == ["teams_chat:c1:m1", "teams_chat:c1:m2"]
    assert ChatSource(settings, FakeGraph()).fetch(lambda k: True) == []


def test_one_microsoft_sign_in_covers_enabled_sources(settings):
    from inbox_agent.sources.graph import GraphClient, delegated_scopes
    from inbox_agent.sources.outlook import OutlookClient

    assert "Chat.Read" not in delegated_scopes(settings)
    settings.teams_chats_enabled = settings.meetings_enabled = True
    scopes = delegated_scopes(settings)
    assert {"Mail.ReadWrite", "Chat.Read", "OnlineMeetingTranscript.Read.All"} <= set(scopes)
    g = GraphClient(settings)
    g.token = lambda: "shared"
    assert OutlookClient(settings, graph=g)._token() == "shared"  # Outlook uses the same sign-in


def test_parsers():
    from inbox_agent.sources.teams import html_to_text, vtt_to_text

    assert vtt_to_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Sam>Can we add PDF?</v>") == "Sam: Can we add PDF?"
    assert html_to_text("<p>Hello<br>there &amp; you</p>") == "Hello\nthere & you"


def test_hubspot_fetch_pages_past_processed_threads(settings):
    import httpx

    from inbox_agent.sources.hubspot import HubSpotClient

    def message(mid):
        return {
            "id": mid, "type": "MESSAGE", "direction": "INCOMING", "createdAt": "2026-11-18T10:00:00Z",
            "senders": [{"name": "X", "actorId": "V-1", "deliveryIdentifier": {"type": "HS_EMAIL_ADDRESS", "value": "x@example.com"}}],
            "subject": "s", "text": "hi", "channelId": "1002", "channelAccountId": "9",
        }

    def handler(request):
        path, params = request.url.path, request.url.params
        if path.endswith("/threads"):
            if params.get("after") == "p2":
                return httpx.Response(200, json={"results": [{"id": "t2", "inboxId": "1"}]})
            return httpx.Response(200, json={"results": [{"id": "t1", "inboxId": "1"}], "paging": {"next": {"after": "p2"}}})
        thread = path.split("/threads/")[1].split("/")[0]
        return httpx.Response(200, json={"results": [message(f"msg-{thread}")]})

    client = HubSpotClient(settings, http=httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(handler)))
    got = client.fetch_new(1, is_processed=lambda k: k == "hubspot:1:msg-t1")
    assert [e.message_id for e in got] == ["msg-t2"]


def test_iris_prompts_leave_out_editor_notes_placeholders_and_files_she_does_not_need(tmp_path):
    import shutil

    from inbox_agent.drafter import load_system_prompt
    from inbox_agent.triage import Triager

    prompts = tmp_path / "prompts"
    shutil.copytree(Path(__file__).parent.parent / "prompts", prompts)
    draft = load_system_prompt(prompts)
    assert "Draft only" in draft and "Which emails reach you" in draft and "[CONFIRM: delivery date]" in draft
    assert "<!--" not in draft and "[Product name]" not in draft and "Platform knowledge base" not in draft  # only placeholders
    t = Triager(llm=None, prompts_dir=prompts)
    assert "Categories" in t.system and "Extracting asks from a meeting transcript" not in t.system
    assert "Extracting asks from a meeting transcript" in t.extract_system and "Email style" not in t.system
    (prompts / "knowledge_base.md").write_text("# Facts\n- Support hours: 9:00-18:00 IST\n", encoding="utf-8")
    assert "Support hours: 9:00-18:00 IST" in load_system_prompt(prompts)  # edits apply at once


# ---------------------------------------------------------------- allowed sender domains (2026-11-30)
def _from(addr, mid):
    e = _email(mid)
    e.sender_email = addr
    return e


def test_default_allowed_domains_and_exact_matching():
    s = Settings(_env_file=None)
    assert s.allowed_domain_list == ["example.com", "example.org", "platform.example"]
    assert s.sender_allowed("Bal@example.com") and s.sender_allowed("ops@example.org") and s.sender_allowed("x@platform.example")
    for bad in ("a@example.com.co", "a@example-com.net", "a@example.comwork", "a@mail.example.com", "a@example.net", "example.com", ""):
        assert not s.sender_allowed(bad), bad
    assert s.sender_allowed("", required=False)  # items without a sender address (Teams, meetings) are not filtered
    s2 = Settings(_env_file=None, allowed_sender_domains=" @example.com , ,example.org ")
    assert s2.allowed_domain_list == ["example.com", "example.org"]
    assert Settings(_env_file=None, allowed_sender_domains="").sender_allowed("anyone@anywhere.com")  # blank = no filter


def test_other_domains_never_reach_iris(settings):
    s = settings.model_copy(update={"allowed_sender_domains": "example.com,example.org,platform.example"})
    emails = [_from("bal@example.com", "m1"), _from("ann@client.com", "m2"), _from("spoof@example.com.co", "m3")]
    agent, _ = make_agent(s, MESSAGE, emails)
    r = agent.run_once()
    assert (r.fetched, r.messages, r.blocked, r.pushed) == (3, 1, 2, 1)
    assert [i.sender_email for i in agent.store.list_items()] == ["bal@example.com"]  # nothing stored or pushed for the others
    assert agent.triager.llm.last_user.count("bal@example.com") >= 1 and "ann@client.com" not in agent.triager.llm.last_user
    assert agent.store.is_processed(emails[1].dedupe_key) and agent.run_once().fetched == 0  # marked read: not read again


def test_excel_rows_from_other_domains_are_blocked_but_teams_posts_pass(settings):
    s = settings.model_copy(update={"allowed_sender_domains": "example.com"})
    row_out = InboundItem(source="excel", source_key="excel:1", title="Export", text="please", sender_email="x@client.com")
    row_in = InboundItem(source="excel", source_key="excel:2", title="Export", text="please", sender_email="y@example.com")
    post = InboundItem(source="teams_channel", source_key="teams_channel:t:c:1", title="Ask", text="can we add X?")
    llm = ScriptedLLM(REQUEST, REQUEST)
    agent = InboxAgent(s, store=SqliteStore(s.sqlite_path), triager=Triager(llm, PROMPTS), outlook=FakeOutlook([]),
                       hubspot=None, factory=FakeFactory(), sources=[FakeSource([row_out, row_in, post])])
    agent.hubspot = None
    r = agent.run_once()
    assert (r.blocked, r.requests, len(llm.calls)) == (1, 2, 2)


def test_no_draft_for_a_sender_outside_the_allowed_domains(settings):
    agent, outlook = make_agent(settings, MESSAGE, [_email()])  # stored while the filter was off
    agent.run_once()
    [item] = agent.store.list_items()
    agent.s = settings.model_copy(update={"allowed_sender_domains": "example.com"})
    with pytest.raises(ValueError, match="not in an allowed sender domain"):
        agent.draft_reply(item.id)
    assert outlook.drafts == {}

    agent.s = settings.model_copy(update={"allowed_sender_domains": "client.com,example.com"})
    agent.draft_reply(item.id)  # allowed now: the model is told the current list
    assert "Allowed sender domains: @client.com, @example.com" in agent.drafter.llm.last_user


def test_no_draft_for_emails_not_about_product(settings):
    skip = '{"action":"skip","reason":"Not about Product","priority":"normal","subject":"","body":""}'
    agent, outlook = make_agent(settings, MESSAGE, [_email()], draft_reply=skip)
    agent.run_once()
    [item] = agent.store.list_items()
    with pytest.raises(ValueError, match="only for emails about Product"):
        agent.draft_reply(item.id)
    assert outlook.drafts == {}
    assert "Not about the Product product".lower() in load_drafting_prompt().lower()


def load_drafting_prompt():
    from inbox_agent.drafter import load_system_prompt

    return load_system_prompt(PROMPTS)
