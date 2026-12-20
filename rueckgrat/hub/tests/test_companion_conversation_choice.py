"""#319 a companion that reaches out reads the summaries of its conversations with the contact and chooses to continue
one of them or start a new conversation; summaries that are not current are updated first. the choice is used for both
versions of the held reach-out (surprise and reach_out).
run from rueckgrat/hub (pytest.ini). no network, no docker, no model calls: the llm and the embedding are replaced."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

# sandbox_volume and a tool first: importing companion_job first loads app.companion
# and app.agent_jobs mid-way through the tools package and hits a circular import
from app.utils.sandbox_volume import SandboxVolume  # noqa: F401 (import order)
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.utils.db import ChatDB
from app.companion import companion_job
from app.companion.companion_job import CompanionJob
from app.companion.outreach import Outreach
from app.companion.settings import CompanionSettings
from app.maintenance import conversation_summary

TZ = ZoneInfo("Pacific/Auckland")
NOW = datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)     # 14:00 in Auckland, not quiet hours
WINDOW = timedelta(hours=2)      # past the default reach-out window (1h)


class FakeInfrastructure:
    """answers the summary calls and the conversation choice, records every prompt it got"""

    def __init__(self, choice):
        self.choice = choice
        self.prompts = []
        self.summarized = []

    def long_reply_tokens(self):
        return 1024

    def chat(self, messages, **kwargs):
        system, user = messages[0]["content"], messages[-1]["content"]
        self.prompts.append(user)
        if system == conversation_summary.prompts.SUMMARY_SYSTEM_PROMPT:
            self.summarized.append(user)
            return "SUMMARY OF: " + " | ".join(line for line in user.splitlines() if line.startswith("- "))
        if "decide where your message belongs" in user:
            return json.dumps({"conversation": self.choice})
        raise AssertionError(f"unexpected model call: {user[:200]}")

    def choice_prompt(self) -> str:
        found = [p for p in self.prompts if "decide where your message belongs" in p]
        assert len(found) == 1, found
        return found[0]


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(conversation_summary, "embed_text", lambda infrastructure, text: None)
    db = ChatDB(str(tmp_path / "hub.db"))
    user_id = db.create_user("martin")
    contact_id = db.create_contact(user_id, "Mira")
    db.set_contact_companion(user_id, contact_id, True)
    outreach = Outreach()
    outreach.configure(db)
    outreach.store().take(contact_id)
    yield db, user_id, contact_id
    outreach.store().take(contact_id)
    for session in list(outreach._open):
        outreach.on_closed(session)


def conversation(db, user_id, contact_id, texts, summary=None, stale=False):
    """a conversation with these messages, optionally with a summary that is current or stale"""
    conversation_id = db.create_conversation(user_id, contact_id)
    for i, text in enumerate(texts):
        db.add_message(conversation_id, "user" if i % 2 == 0 else "assistant", text, "x")
    if summary:
        # a summary made after the last message is current, one made before it is stale
        db.set_conversation_summary(conversation_id, summary, "2000-01-01 00:00:00" if stale else "2999-01-01 00:00:00")
    return conversation_id


def job(db, user_id, contact_id, infrastructure):
    row = {"id": None, "kind": "check_in", "note": "", "user_id": user_id, "contact_id": contact_id}
    j = CompanionJob(row, db, infrastructure, None, TZ, NOW)
    j.settings = CompanionSettings(db.get_contact_by_id(contact_id))
    return j


def reach_out(j, user_id, latest_id):
    local = NOW.astimezone(TZ)
    message = {"send": True, "reach_out": "How did the job interview go?", "surprise": "Oh, you are here! How did the interview go?"}
    return j._maybe_message(message, user_id, latest_id, "Mira", local, None, 0, False)


def message_conversations(db, conversation_ids):
    return {cid: [m["content"] for m in db.get_messages_by_conversation(cid, 50)] for cid in conversation_ids}


# ---------------------------------------------------------------- summaries

def test_stale_and_missing_summaries_are_updated_before_the_decision(world):
    db, user_id, contact_id = world
    old = conversation(db, user_id, contact_id, ["my job interview is on friday", "good luck!"], summary="old summary", stale=True)
    latest = conversation(db, user_id, contact_id, ["let us talk about the garden", "sure"])     # no summary yet
    infra = FakeInfrastructure(choice=old)

    reach_out(job(db, user_id, contact_id, infra), user_id, latest)

    assert len(infra.summarized) == 2
    prompt = infra.choice_prompt()
    assert infra.prompts.index(prompt) > max(infra.prompts.index(s) for s in infra.summarized)   # updated before deciding
    assert "old summary" not in prompt
    assert prompt.count("SUMMARY OF:") == 2
    assert "my job interview is on friday" in prompt and "let us talk about the garden" in prompt
    assert db.get_conversation(old)["summary"].startswith("SUMMARY OF:")
    assert db.get_conversation(latest)["summary"].startswith("SUMMARY OF:")


def test_current_summaries_are_used_without_being_made_again(world):
    db, user_id, contact_id = world
    old = conversation(db, user_id, contact_id, ["my job interview is on friday"], summary="They talked about the job interview.")
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    infra = FakeInfrastructure(choice=old)

    reach_out(job(db, user_id, contact_id, infra), user_id, latest)

    assert infra.summarized == []
    prompt = infra.choice_prompt()
    assert "They talked about the job interview." in prompt and "They talked about the garden." in prompt
    assert f"- id {old}," in prompt and f"- id {latest}," in prompt


# ---------------------------------------------------------------- the choice

def test_choosing_an_older_conversation_posts_the_reach_out_there(world):
    db, user_id, contact_id = world
    old = conversation(db, user_id, contact_id, ["my job interview is on friday"], summary="They talked about the job interview.")
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    j = job(db, user_id, contact_id, FakeInfrastructure(choice=old))

    message_id, reason = reach_out(j, user_id, latest)
    assert message_id is None and reason == "held"
    assert Outreach().pending(contact_id)["conversation_id"] == old
    assert j.log["conversation"] == f"continues #{old}"

    posted = Outreach().deliver_due(NOW + WINDOW + timedelta(seconds=1))
    assert len(posted) == 1
    texts = message_conversations(db, [old, latest])
    assert texts[old][-1] == "How did the job interview go?"
    assert texts[latest] == ["the tomatoes are ripe"]
    assert len(db.get_conversations(user_id, contact_id)) == 2


def test_choosing_an_older_conversation_posts_the_surprise_there_too(world):
    db, user_id, contact_id = world
    old = conversation(db, user_id, contact_id, ["my job interview is on friday"], summary="They talked about the job interview.")
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    reach_out(job(db, user_id, contact_id, FakeInfrastructure(choice=old)), user_id, latest)

    # the user opens the contact on its latest conversation before the window passes
    posted = Outreach().on_opened(user_id, contact_id, latest, session=7, now=NOW + timedelta(minutes=1))
    assert posted
    texts = message_conversations(db, [old, latest])
    assert texts[old][-1] == "Oh, you are here! How did the interview go?"
    assert texts[latest] == ["the tomatoes are ripe"]


def test_choosing_a_new_conversation_opens_one_when_the_reach_out_is_posted(world):
    db, user_id, contact_id = world
    old = conversation(db, user_id, contact_id, ["my job interview is on friday"], summary="They talked about the job interview.")
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    j = job(db, user_id, contact_id, FakeInfrastructure(choice="new"))

    reach_out(j, user_id, latest)
    assert j.log["conversation"] == "new conversation"
    assert len(db.get_conversations(user_id, contact_id)) == 2     # nothing opened while held

    Outreach().deliver_due(NOW + WINDOW + timedelta(seconds=1))
    ids = [c["id"] for c in db.get_conversations(user_id, contact_id)]
    assert len(ids) == 3
    new = max(ids)
    assert new not in (old, latest)
    texts = message_conversations(db, [old, latest, new])
    assert texts[new] == ["How did the job interview go?"]
    assert texts[old] == ["my job interview is on friday"] and texts[latest] == ["the tomatoes are ripe"]


def test_choosing_a_new_conversation_opens_one_for_the_surprise_too(world):
    db, user_id, contact_id = world
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    reach_out(job(db, user_id, contact_id, FakeInfrastructure(choice="new")), user_id, latest)

    Outreach().on_opened(user_id, contact_id, latest, session=8, now=NOW + timedelta(minutes=1))
    ids = [c["id"] for c in db.get_conversations(user_id, contact_id)]
    assert len(ids) == 2
    new = max(ids)
    assert new != latest
    texts = message_conversations(db, [latest, new])
    assert texts[new] == ["Oh, you are here! How did the interview go?"]
    assert texts[latest] == ["the tomatoes are ripe"]


def test_a_dropped_new_conversation_choice_leaves_no_empty_conversation(world):
    db, user_id, contact_id = world
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    reach_out(job(db, user_id, contact_id, FakeInfrastructure(choice="new")), user_id, latest)

    assert Outreach().on_typing(user_id, contact_id)
    assert len(db.get_conversations(user_id, contact_id)) == 1


def test_a_new_conversation_choice_uses_the_latest_when_it_is_still_empty(world):
    db, user_id, contact_id = world
    conversation(db, user_id, contact_id, ["my job interview is on friday"], summary="They talked about the job interview.")
    empty = db.create_conversation(user_id, contact_id)
    j = job(db, user_id, contact_id, FakeInfrastructure(choice="new"))

    reach_out(j, user_id, empty)
    assert Outreach().pending(contact_id)["conversation_id"] == empty
    assert not Outreach().pending(contact_id)["new_conversation"]


def test_an_unusable_choice_stays_in_the_latest_conversation(world):
    db, user_id, contact_id = world
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"], summary="They talked about the garden.")
    reach_out(job(db, user_id, contact_id, FakeInfrastructure(choice=999999)), user_id, latest)
    pending = Outreach().pending(contact_id)
    assert pending["conversation_id"] == latest and not pending["new_conversation"]


def test_nothing_said_yet_asks_no_choice(world):
    db, user_id, contact_id = world
    latest = db.create_conversation(user_id, contact_id)
    infra = FakeInfrastructure(choice="new")
    reach_out(job(db, user_id, contact_id, infra), user_id, latest)
    assert infra.prompts == []
    assert Outreach().pending(contact_id)["conversation_id"] == latest


def test_a_pass_that_stays_quiet_reads_no_summaries(world):
    db, user_id, contact_id = world
    latest = conversation(db, user_id, contact_id, ["the tomatoes are ripe"])
    infra = FakeInfrastructure(choice="new")
    j = job(db, user_id, contact_id, infra)
    assert j._maybe_message({"send": False, "reason": "nothing new"}, user_id, latest, "Mira", NOW.astimezone(TZ), None, 0, False)[0] is None
    assert infra.prompts == []
