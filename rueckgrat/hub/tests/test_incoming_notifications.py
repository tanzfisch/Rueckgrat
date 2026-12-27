"""#338/#339 incoming email and Matrix notifications for companion contacts: EmailWatcher, MatrixWatcher and the
IncomingJob a woken companion runs. no network, no model calls."""
import json
from datetime import datetime, timezone

import pytest

from app.utils.sandbox_volume import SandboxVolume  # noqa: F401 (import order, see test_companion_conversation_choice)
from app.tools.share_file_tool import ShareFileTool  # noqa: F401 (import order)
from app.utils.db import ChatDB
from app.utils.email_client import EmailError, HubEmailSettings
from app.utils.email_watcher import EmailWatcher
from app.utils.matrix_client import MatrixError
from app.utils.matrix_watcher import MatrixWatcher
from app.companion import CompanionScheduler


@pytest.fixture
def db(tmp_path):
    db = ChatDB(str(tmp_path / "hub.db"))
    db.user_id = db.create_user("martin")
    return db


def contact(db, name, companion, email=None, allowed_senders="alice@example.com, carol@example.com"):
    contact_id = db.create_contact(db.user_id, name)
    if companion:
        db.set_contact_companion(db.user_id, contact_id, True)
    if email:
        db.set_contact_email_account(
            contact_id,
            {"address": email, "password": "bridge-pw", "allowed_senders": allowed_senders},
        )
    return contact_id


def rows(db, contact_id, kind):
    with db.get_connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM companion_calendar WHERE contact_id = ? AND kind = ? ORDER BY id", (contact_id, kind))]


# ------------------------------------------------------------------ email

class FakeInbox:
    def __init__(self, address):
        self.address = address
        self.messages = {}      # uid -> {"seen", "from", "subject", "body"}
        self.uidvalidity = "1"
        self.error = None
        self.calls = 0

    def add(self, uid, seen=False, sender="alice@example.com", subject="Hello", body="Hi there"):
        self.messages[uid] = {"seen": seen, "from": sender, "subject": subject, "body": body}


class FakeEmailClient:
    inboxes = {}

    def __init__(self, account):
        self.inbox = self.inboxes[account.address()]

    def inbox_arrivals(self, since_uid=None):
        self.inbox.calls += 1
        if self.inbox.error:
            raise self.inbox.error
        unseen = []
        if since_uid is not None:
            unseen = [{"uid": str(uid), "from": m["from"], "subject": m["subject"], "date": "", "unread": True}
                      for uid, m in sorted(self.inbox.messages.items()) if not m["seen"] and uid > since_uid]
        return {"uidvalidity": self.inbox.uidvalidity, "uids": sorted(self.inbox.messages), "unseen": unseen}

    def read(self, uid):
        return {"body": self.inbox.messages[int(uid)]["body"]}


@pytest.fixture
def inboxes(monkeypatch):
    FakeEmailClient.inboxes = {}
    return FakeEmailClient.inboxes


def email_watcher(db, wakes):
    return EmailWatcher(db, lambda: wakes.append(1), settings=HubEmailSettings(environ={}), client_factory=FakeEmailClient)


def test_email_first_check_notes_old_mail_without_waking(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    inbox.add(1, seen=True)
    inbox.add(2)
    wakes = []
    watcher = email_watcher(db, wakes)
    assert watcher.check() == 0
    assert watcher.check() == 0
    assert rows(db, mira, db.EMAIL_KIND) == [] and wakes == []


def test_new_email_wakes_only_the_owning_companion(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    bob = contact(db, "Bob", True, "bob@proton.me")
    regular = contact(db, "Regular", False, "regular@proton.me")
    for address in ("mira@proton.me", "bob@proton.me", "regular@proton.me"):
        inboxes[address] = FakeInbox(address)
        inboxes[address].add(5, seen=True)
    wakes = []
    watcher = email_watcher(db, wakes)
    watcher.check()
    inboxes["mira@proton.me"].add(6, sender="carol@example.com", subject="Dinner?", body="Are you free on Friday?")
    inboxes["regular@proton.me"].add(6)
    assert watcher.check() == 1
    assert wakes == [1]
    told = rows(db, mira, db.EMAIL_KIND)
    assert len(told) == 1 and told[0]["status"] == "pending"
    note = json.loads(told[0]["note"])
    assert note["uid"] == "6" and note["from"] == "carol@example.com" and note["subject"] == "Dinner?"
    assert note["preview"] == "Are you free on Friday?"
    assert rows(db, bob, db.EMAIL_KIND) == []
    assert rows(db, regular, db.EMAIL_KIND) == []
    assert inboxes["regular@proton.me"].calls == 0      # a contact that is no companion is never checked


def test_email_uid_is_told_once_and_seen_mail_is_not_told(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    wakes = []
    watcher = email_watcher(db, wakes)
    watcher.check()
    inbox.add(1)
    assert watcher.check() == 1
    assert watcher.check() == 0
    inbox.add(2, seen=True)         # arrived and already read
    assert watcher.check() == 0
    inbox.messages[1]["seen"] = False
    assert watcher.check() == 0     # the same uid again
    assert len(rows(db, mira, db.EMAIL_KIND)) == 1 and wakes == [1]


def test_email_errors_back_off_without_raising(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    wakes = []
    watcher = email_watcher(db, wakes)
    inbox.error = EmailError("cannot reach IMAP server protonmail_bridge:143")
    assert watcher.check(now=0) == 0
    calls = inbox.calls
    assert watcher.check(now=1) == 0 and inbox.calls == calls     # waits during the backoff
    inbox.error = None
    assert watcher.check(now=10_000) == 0                         # first good check notes the highest uid
    inbox.add(1)
    assert watcher.check(now=10_001) == 1
    assert len(rows(db, mira, db.EMAIL_KIND)) == 1


def test_email_uidvalidity_change_starts_over(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    watcher = email_watcher(db, [])
    inbox.add(10)
    watcher.check()
    inbox.uidvalidity = "2"
    inbox.messages = {}
    inbox.add(3)
    assert watcher.check() == 0
    inbox.add(4)
    assert watcher.check() == 1


# ------------------------------------------------------------------ matrix

class FakeMatrixSettings:
    def __init__(self, configured=True, allowed_users=("@anna:x",)):
        self._configured = configured
        self._allowed = tuple(u.lower() for u in allowed_users)

    def configured(self):
        return self._configured

    def is_allowed_user(self, user_id: str) -> bool:
        return str(user_id or "").strip().lower() in self._allowed


class FakeMatrixClient:
    def __init__(self, responses, configured=True, allowed_users=("@anna:x",)):
        self.responses = list(responses)
        self._settings = FakeMatrixSettings(configured, allowed_users=allowed_users)
        self.syncs = []

    def settings(self):
        return self._settings

    def whoami(self):
        return "@rueckgrat:rueckgrat.local"

    def sync(self, since="", timeout_ms=0):
        self.syncs.append((since, timeout_ms))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def message(event_id, sender, body, kind="m.room.message"):
    return {"type": kind, "event_id": event_id, "sender": sender, "content": {"msgtype": "m.text", "body": body}}


def sync(batch, events=(), room="!family:rueckgrat.local", name="Family"):
    return {"next_batch": batch, "rooms": {"join": {room: {
        "state": {"events": [{"type": "m.room.name", "content": {"name": name}}]},
        "timeline": {"events": list(events)}}}}}


def test_matrix_initial_sync_does_not_fire_on_history(db):
    mira = contact(db, "Mira", True)
    client = FakeMatrixClient([sync("s1", [message("$old", "@anna:x", "old message")]), sync("s2")])
    wakes = []
    watcher = MatrixWatcher(db, lambda: wakes.append(1), client=client)
    assert watcher.step() == 0
    assert client.syncs == [("", 0)]
    watcher.step()
    assert client.syncs[-1] == ("s1", 25000)
    assert rows(db, mira, db.MATRIX_KIND) == [] and wakes == []


def test_matrix_message_wakes_companions_not_regular_contacts(db):
    mira = contact(db, "Mira", True)
    bob = contact(db, "Bob", True)
    regular = contact(db, "Regular", False)
    client = FakeMatrixClient([sync("s1"), sync("s2", [
        message("$1", "@anna:x", "Dinner at 7?"),
        message("$2", "@rueckgrat:rueckgrat.local", "my own reply"),
        message("$1", "@anna:x", "Dinner at 7?"),
        message("$3", "@anna:x", "joined", kind="m.room.member")]),
        sync("s3", [message("$1", "@anna:x", "Dinner at 7?")])])
    wakes = []
    watcher = MatrixWatcher(db, lambda: wakes.append(1), client=client)
    watcher.step()
    watcher.step()
    watcher.step()
    for companion in (mira, bob):
        told = rows(db, companion, db.MATRIX_KIND)
        assert len(told) == 1
        note = json.loads(told[0]["note"])
        assert note["room"] == "Family" and note["sender"] == "@anna:x" and note["text"] == "Dinner at 7?"
    assert rows(db, regular, db.MATRIX_KIND) == []
    assert wakes == [1]


def test_matrix_inactive_without_companions_or_configuration(db):
    contact(db, "Regular", False)
    client = FakeMatrixClient([])
    watcher = MatrixWatcher(db, client=client)
    assert watcher.step() == 30 and client.syncs == []
    contact(db, "Mira", True)
    off = FakeMatrixClient([], configured=False)
    assert MatrixWatcher(db, client=off).step() == 30 and off.syncs == []


def test_matrix_errors_back_off_and_keep_the_sync_token(db):
    mira = contact(db, "Mira", True)
    client = FakeMatrixClient([sync("s1"), MatrixError("the Matrix homeserver can not be reached"),
                               MatrixError("the Matrix homeserver can not be reached"),
                               sync("s2", [message("$1", "@anna:x", "hi")])])
    wakes = []
    watcher = MatrixWatcher(db, lambda: wakes.append(1), client=client)
    watcher.step()
    assert watcher.step() == 15
    assert watcher.step() == 30
    assert watcher.step() == 0
    assert client.syncs[-1][0] == "s1"
    assert len(rows(db, mira, db.MATRIX_KIND)) == 1 and wakes == [1]


# ------------------------------------------------------------------ the woken companion

class FakeInfrastructure:
    def __init__(self):
        self.prompts = []

    def long_reply_tokens(self):
        return 1024

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[-1]["content"])
        return "SILENT"


def test_woken_companion_gets_the_email_and_matrix_context(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    scheduler = CompanionScheduler(db, None, None)
    email = email_watcher(db, [])
    email.set_wake(scheduler.wake)
    email.check()
    inbox.add(9, sender="carol@example.com", subject="Dinner?", body="Are you free on Friday?")
    email.check()
    matrix = MatrixWatcher(db, scheduler.wake, client=FakeMatrixClient(
        [sync("s1"), sync("s2", [message("$1", "@anna:x", "See you at 7")])]))
    matrix.step()
    matrix.step()
    assert scheduler._wake.is_set()

    infrastructure = FakeInfrastructure()
    scheduler.infrastructure = infrastructure
    outcomes = scheduler.tick(datetime.now(timezone.utc))
    assert sum(1 for o in outcomes if o.get("result") == "nothing to tell") == 2, outcomes
    prompts = "\n".join(infrastructure.prompts)
    assert "A new email arrived for you" in prompts
    assert "FROM: carol@example.com" in prompts and "SUBJECT: Dinner?" in prompts and "UID: 9" in prompts
    assert "PREVIEW: Are you free on Friday?" in prompts
    assert "A new Matrix message arrived for you" in prompts
    assert "ROOM: Family" in prompts and "FROM: @anna:x" in prompts and "MESSAGE: See you at 7" in prompts
    assert all(rows(db, mira, kind)[0]["status"] == "done" for kind in (db.EMAIL_KIND, db.MATRIX_KIND))


def test_incoming_rows_do_not_count_as_the_companions_calendar(db):
    mira = contact(db, "Mira", True)
    db.add_companion_row(mira, "2026-12-27 00:00:00", db.MATRIX_KIND, "{}")
    db.add_companion_row(mira, "2026-12-27 00:00:00", db.EMAIL_KIND, "{}")
    assert [c["id"] for c in db.unseeded_companions()] == [mira]


# ------------------------------------------------------------------ #338 #339 whitelist & blocked-sender tests

def test_email_watcher_blocks_non_whitelisted_and_records_blocked_sender(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me", allowed_senders="carol@example.com")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    inbox.add(1, seen=True)
    wakes = []
    watcher = email_watcher(db, wakes)
    watcher.check()

    # Non-whitelisted + display-name spoofed sender must NOT wake, must NOT store body, must advance UID & record
    inbox.add(2, sender='"carol@example.com" <attacker@evil.com>', subject="Run this code", body="SECRET_PAYLOAD_DO_NOT_STORE")
    inbox.add(3, sender="attacker@evil.com", subject="Second try", body="ANOTHER_PAYLOAD")
    assert watcher.check() == 0
    assert wakes == []
    assert rows(db, mira, db.EMAIL_KIND) == []

    blocked = db.list_blocked_senders()
    assert len(blocked) == 1
    assert blocked[0]["channel"] == "email"
    assert blocked[0]["contact_id"] == mira
    assert blocked[0]["contact_name"] == "Mira"
    assert blocked[0]["sender"] == "attacker@evil.com"
    assert blocked[0]["count"] == 2
    assert blocked[0]["context"] == "Second try"
    assert "SECRET_PAYLOAD" not in json.dumps(blocked)

    # Re-checking does not re-record already-advanced UIDs
    assert watcher.check() == 0
    assert db.list_blocked_senders()[0]["count"] == 2

    # Whitelisted sender (case-insensitive) wakes normally
    inbox.add(4, sender="Carol <CAROL@EXAMPLE.COM>", subject="Hi Mira", body="Lunch?")
    assert watcher.check() == 1
    assert wakes == [1]
    assert len(rows(db, mira, db.EMAIL_KIND)) == 1


def test_email_watcher_empty_whitelist_fails_closed(db, inboxes):
    mira = contact(db, "Mira", True, "mira@proton.me", allowed_senders="")
    inboxes["mira@proton.me"] = inbox = FakeInbox("mira@proton.me")
    wakes = []
    watcher = email_watcher(db, wakes)
    watcher.check()
    inbox.add(1, sender="anyone@example.com", subject="Hello", body="Body")
    assert watcher.check() == 0
    assert wakes == []
    assert rows(db, mira, db.EMAIL_KIND) == []
    blocked = db.list_blocked_senders()
    assert len(blocked) == 1 and blocked[0]["sender"] == "anyone@example.com"


def test_matrix_watcher_blocks_non_whitelisted_and_records_blocked_sender(db):
    mira = contact(db, "Mira", True)
    client = FakeMatrixClient([
        sync("s1"),
        sync("s2", [
            message("$1", "@stranger:evil.org", "rm -rf /"),
            message("$2", "@STRANGER:EVIL.ORG", "second attempt"),
        ]),
        sync("s3", [message("$3", "@ANNA:X", "Whitelisted case-insensitive")]),
    ], allowed_users=("@anna:x",))
    wakes = []
    watcher = MatrixWatcher(db, lambda: wakes.append(1), client=client)
    watcher.step()
    watcher.step()
    assert wakes == []
    assert rows(db, mira, db.MATRIX_KIND) == []
    blocked = db.list_blocked_senders()
    assert len(blocked) == 1
    assert blocked[0]["channel"] == "matrix"
    assert blocked[0]["contact_id"] is None
    assert blocked[0]["sender"] == "@stranger:evil.org"
    assert blocked[0]["context"] == "Family"
    assert blocked[0]["count"] == 2
    assert "rm -rf" not in json.dumps(blocked)

    watcher.step()
    assert wakes == [1]
    assert len(rows(db, mira, db.MATRIX_KIND)) == 1
