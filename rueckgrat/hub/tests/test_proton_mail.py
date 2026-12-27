"""#338 unit tests for Proton Mail Bridge service, EmailClient, per-contact EmailTool,
hub-level HubMailer + surveillance alarm email hook, and cluster/contact API routes."""
from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path
import time
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.cluster import ClusterManager, ClusterRouter, StackRenderer
from app.tools.email_tool import EmailTool
from app.tools.tool_registry import ToolRegistry
from app.utils.alarm_engine import AlarmEngine
from app.utils.camera_broker import CameraBroker
from app.utils.db import ChatDB
from app.utils.email_client import (
    EmailAccount,
    EmailClient,
    EmailError,
    HubEmailSettings,
    HubMailer,
)
from app.utils.hub_settings import HubSettings


def _make_raw_email(
    sender="alice@example.com",
    to="bob@proton.me",
    subject="Hello World",
    body="Plain body text.",
    html=None,
    attachments=None,
    message_id="<msg-1@example.com>",
    references="",
) -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = "Sun, 27 Dec 2026 12:00:00 +1300"
    msg["Message-ID"] = message_id
    if references:
        msg["References"] = references
    if html is not None and not body:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(body or "")
        if html is not None:
            msg.add_alternative(html, subtype="html")
    for fname, data in attachments or []:
        msg.add_attachment(data, maintype="application", subtype="pdf", filename=fname)
    return msg.as_bytes()


class FakeIMAP:
    """minimal mock of imaplib.IMAP4 for EmailClient tests"""

    def __init__(self, host, port, timeout=15):
        self.host = host
        self.port = port
        self.logged_in = None
        self.starttls_called = False
        self.selected = None
        self.appended = []
        self.copied = []
        self.stored_flags = []
        self.expunged = False
        self.search_calls = []
        self.messages = {
            "1": {
                "flags": r"(\Seen)",
                "raw": _make_raw_email(
                    sender="alice@example.com",
                    to="contact@proton.me",
                    subject="Old note",
                    body="First message",
                    message_id="<m1@example.com>",
                ),
            },
            "2": {
                "flags": r"()",
                "raw": _make_raw_email(
                    sender="carol@example.com",
                    to="contact@proton.me",
                    subject="Invoice #42",
                    body="Please see attached invoice.",
                    attachments=[("invoice42.pdf", b"%PDF-1.4")],
                    message_id="<m2@example.com>",
                ),
            },
        }

    def starttls(self, ssl_context=None):
        self.starttls_called = True
        return ("OK", [b"Begin TLS"])

    def login(self, user, password):
        self.logged_in = (user, password)
        return ("OK", [b"Logged in"])

    def logout(self):
        return ("BYE", [b"Logout"])

    def select(self, folder="INBOX", readonly=True):
        self.selected = (folder, readonly)
        return ("OK", [str(len(self.messages)).encode("ascii")])

    def list(self):
        return (
            "OK",
            [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren \\Sent) "/" "Sent"',
                b'(\\HasNoChildren \\Drafts) "/" "Drafts"',
                b'(\\HasNoChildren \\Trash) "/" "Trash"',
                b'(\\HasNoChildren) "/" "All Mail"',
            ],
        )

    def uid(self, command, *args):
        cmd = command.lower()
        if cmd == "search":
            self.search_calls.append(args)
            criteria = [str(a) for a in args[1:]]
            if "UNSEEN" in criteria:
                uids = [u for u, m in self.messages.items() if "\\Seen" not in m["flags"]]
            else:
                uids = list(self.messages.keys())
            return ("OK", [" ".join(uids).encode("ascii")])
        if cmd == "fetch":
            uid = str(args[0])
            spec = str(args[1])
            m = self.messages.get(uid)
            if not m:
                return ("NO", [])
            if "RFC822" in spec:
                return ("OK", [(f"{uid} (RFC822)".encode("ascii"), m["raw"])])
            header_only = m["raw"].split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
            meta = f"{uid} (FLAGS {m['flags']} BODY[HEADER.FIELDS])".encode("ascii")
            return ("OK", [(meta, header_only)])
        if cmd == "copy":
            self.copied.append((str(args[0]), str(args[1])))
            return ("OK", [b"Copied"])
        if cmd == "store":
            self.stored_flags.append((str(args[0]), str(args[1]), str(args[2])))
            return ("OK", [b"Stored"])
        return ("NO", [])

    def append(self, folder, flags, date_time, message):
        self.appended.append((folder, flags, message))
        return ("OK", [b"Appended"])

    def expunge(self):
        self.expunged = True
        return ("OK", [b"Expunged"])


class FakeSMTP:
    """minimal mock of smtplib.SMTP for EmailClient tests"""

    def __init__(self, host, port, timeout=15):
        self.host = host
        self.port = port
        self.starttls_called = False
        self.logged_in = None
        self.sent = []

    def ehlo(self):
        return (250, b"OK")

    def has_extn(self, name):
        return name.lower() == "starttls"

    def starttls(self, context=None):
        self.starttls_called = True
        return (220, b"Ready")

    def login(self, user, password):
        self.logged_in = (user, password)
        return (235, b"Auth OK")

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent.append((msg, from_addr, list(to_addrs or [])))
        return {}

    def quit(self):
        return (221, b"Bye")


# ------------------------------------------------------------ 1. EmailClient tests

def test_email_client_full_operations():
    account = EmailAccount(
        "contact@proton.me",
        "bridge-secret",
        "protonmail_bridge",
        143,
        "protonmail_bridge",
        25,
        allowed_senders="alice@example.com, carol@example.com, dave@example.com, eve@example.com",
    )
    client = EmailClient(account)
    imap_instances = []
    smtp_instances = []

    def make_imap(host, port, timeout=15):
        inst = FakeIMAP(host, port, timeout=timeout)
        imap_instances.append(inst)
        return inst

    def make_smtp(host, port, timeout=15):
        inst = FakeSMTP(host, port, timeout=timeout)
        smtp_instances.append(inst)
        return inst

    with patch("app.utils.email_client.imaplib.IMAP4", side_effect=make_imap), \
         patch("app.utils.email_client.smtplib.SMTP", side_effect=make_smtp):
        # status
        st = client.status()
        assert st == {"ok": True, "address": "contact@proton.me", "imap": "ok", "smtp": "ok", "messages": 2, "unread": 1}
        assert imap_instances[-1].starttls_called is True
        assert smtp_instances[-1].starttls_called is True

        # folders
        folders = client.folders()
        assert folders == ["INBOX", "Sent", "Drafts", "Trash", "All Mail"]

        # list_messages (newest first) & unread_only
        msgs = client.list_messages("INBOX", limit=10)
        assert [m["uid"] for m in msgs] == ["2", "1"]
        assert msgs[0]["unread"] is True
        assert msgs[1]["unread"] is False
        unread = client.list_messages("INBOX", unread_only=True)
        assert [m["uid"] for m in unread] == ["2"]

        # search
        found = client.search(query="invoice", sender="carol", subject="Invoice")
        assert len(found) == 2
        assert "FROM" in imap_instances[-1].search_calls[0]
        assert "SUBJECT" in imap_instances[-1].search_calls[0]
        assert "TEXT" in imap_instances[-1].search_calls[0]

        # read (including attachments)
        full = client.read("2")
        assert full["subject"] == "Invoice #42"
        assert "attached invoice" in full["body"]
        assert full["attachments"] == ["invoice42.pdf"]
        assert full["message_id"] == "<m2@example.com>"

        # draft
        dr = client.draft("dave@example.com", "Draft subj", "Draft body")
        assert dr["status"] == "draft_saved"
        assert len(imap_instances[-1].appended) == 1
        assert r"(\Draft)" in imap_instances[-1].appended[0][1]

        # send
        sent = client.send("dave@example.com", "Hello", "Body text", cc="eve@example.com")
        assert sent["status"] == "sent"
        sent_msg, from_addr, to_addrs = smtp_instances[-1].sent[0]
        assert from_addr == "contact@proton.me"
        assert to_addrs == ["dave@example.com", "eve@example.com"]
        assert sent_msg["Subject"] == "Hello"

        # reply (proper threading headers)
        rep = client.reply("2", "Got it, thanks!")
        assert rep["status"] == "replied"
        assert rep["subject"] == "Re: Invoice #42"
        rep_msg, _, _ = smtp_instances[-1].sent[0]
        assert rep_msg["In-Reply-To"] == "<m2@example.com>"
        assert rep_msg["References"] == "<m2@example.com>"

        # move
        mv = client.move("2", "Archive")
        assert mv["status"] == "moved"
        assert imap_instances[-1].copied == [("2", "Archive")]
        assert imap_instances[-1].expunged is True

        # mark_read / mark_unread
        mr = client.mark_read("2")
        assert mr["status"] == "marked_read"
        assert imap_instances[-1].stored_flags == [("2", "+FLAGS", r"(\Seen)")]
        mu = client.mark_unread("2")
        assert mu["status"] == "marked_unread"
        assert imap_instances[-1].stored_flags == [("2", "-FLAGS", r"(\Seen)")]

        # delete (moves to Trash unless permanent or already in Trash)
        d1 = client.delete("2", folder="INBOX")
        assert d1["status"] == "moved"
        assert d1["to_folder"] == "Trash"
        d2 = client.delete("2", folder="Trash")
        assert d2["status"] == "deleted"
        assert imap_instances[-1].expunged is True


def test_email_client_unconfigured():
    client = EmailClient(EmailAccount("", ""))
    st = client.status()
    assert st["ok"] is False
    with pytest.raises(EmailError):
        client.folders()


# ------------------------------------------------------------ 2. Per-contact DB & strict isolation

def test_contact_email_storage_and_strict_isolation(tmp_path):
    db = ChatDB(str(tmp_path / "hub.db"))
    uid = db.create_user("martin", "pw")
    c_alice = db.create_contact(uid, "Alice")
    c_bob = db.create_contact(uid, "Bob")
    c_none = db.create_contact(uid, "NoMail")

    pub_a = db.set_contact_email_account(c_alice, {"address": "alice.ai@proton.me", "password": "pw-alice"})
    assert pub_a["address"] == "alice.ai@proton.me"
    assert pub_a["password_set"] is True
    assert "password" not in pub_a

    # Blank password preserves stored password
    pub_a2 = db.set_contact_email_account(c_alice, {"address": "alice2.ai@proton.me", "password": ""})
    assert pub_a2["address"] == "alice2.ai@proton.me"
    assert pub_a2["password_set"] is True
    assert db.get_contact_email_account(c_alice)["password"] == "pw-alice"

    db.set_contact_email_account(c_bob, {"address": "bob.ai@proton.me", "password": "pw-bob"})

    seen_accounts = []

    class StubClient:
        def __init__(self, account: EmailAccount):
            seen_accounts.append(account.address())
            self._account = account

        def status(self):
            return {"ok": True, "address": self._account.address(), "messages": 3, "unread": 1}

    settings = HubEmailSettings(HubSettings(tmp_path / "hub_settings.json"), environ={})
    orig_settings, orig_factory = EmailTool.hub_email_settings, EmailTool.client_factory
    try:
        EmailTool.hub_email_settings = settings
        EmailTool.client_factory = StubClient

        # Alice only accesses Alice's account
        t_alice = EmailTool(db, None, uid, c_alice, 1, {"action": "status"})
        t_alice.execute()
        assert seen_accounts == ["alice2.ai@proton.me"]
        assert "alice2.ai@proton.me" in t_alice.get_result()['email']["text"]

        # Bob only accesses Bob's account
        t_bob = EmailTool(db, None, uid, c_bob, 2, {"action": "status"})
        t_bob.execute()
        assert seen_accounts == ["alice2.ai@proton.me", "bob.ai@proton.me"]
        assert "bob.ai@proton.me" in t_bob.get_result()['email']["text"]

        # Unconfigured contact gets a clear error and never touches another contact's mailbox
        t_none = EmailTool(db, None, uid, c_none, 3, {"action": "list"})
        t_none.execute()
        assert seen_accounts == ["alice2.ai@proton.me", "bob.ai@proton.me"]
        assert "does not have a Proton Mail account configured" in t_none.get_result()['email']["error"]
    finally:
        EmailTool.hub_email_settings = orig_settings
        EmailTool.client_factory = orig_factory


# ------------------------------------------------------------ 3. HubMailer & Surveillance alert hook

def test_hub_mailer_and_surveillance_alert_with_snapshot(tmp_path):
    settings = HubEmailSettings(HubSettings(tmp_path / "hub_settings.json"), environ={})
    settings.save({
        "hub_address": "rueckgrat@proton.me",
        "hub_password": "hub-bridge-pw",
        "alert_recipient": "martin@example.com",
    })
    assert settings.configured() is True
    assert settings.alert_configured() is True
    assert settings.public()["hub_password_set"] is True
    assert "hub_password" not in settings.public()

    sent_calls = []

    class StubClient:
        def __init__(self, account: EmailAccount):
            self._account = account

        def send(self, to, subject, body, cc="", bcc="", attachments=None):
            sent_calls.append({
                "from": self._account.address(),
                "to": to,
                "subject": subject,
                "body": body,
                "attachments": attachments,
            })
            return {"status": "sent", "from": self._account.address(), "to": to, "subject": subject}

    mailer = HubMailer(settings=settings, client_factory=StubClient)

    # Wire through CameraBroker -> _send_alarm_email with an ImageStore snapshot
    db = ChatDB(str(tmp_path / "hub.db"))
    snap_file = tmp_path / "event_snap.jpg"
    snap_file.write_bytes(b"\xff\xd8\xff\xe0FAKEJPEG")
    fake_store = MagicMock()
    fake_store.path.return_value = snap_file

    broker = CameraBroker(db, MagicMock(), image_store=fake_store, hub_mailer=mailer)
    event = {"id": 7, "camera_id": 1, "kind": "unknown_face", "image_key": "event_snap.jpg"}
    payload = {
        "event_id": 7,
        "camera_id": 1,
        "camera": "Driveway",
        "kind": "unknown_face",
        "category": "intruder",
        "situation": "Night",
        "message": "Unknown person at Driveway",
    }
    broker._send_alarm_email(event, payload)

    assert len(sent_calls) == 1
    call = sent_calls[0]
    assert call["from"] == "rueckgrat@proton.me"
    assert call["to"] == "martin@example.com"
    assert "Driveway" in call["subject"]
    assert "intruder" in call["subject"]
    assert call["attachments"] == [("event_snap.jpg", b"\xff\xd8\xff\xe0FAKEJPEG", "image/jpeg")]

    # Verify AlarmEngine._fire_active triggers send_email_alert callback
    received = []
    engine = AlarmEngine(
        db=db,
        send_to_users=lambda p: None,
        trigger_deterrence=lambda *a: None,
        talk_start=lambda cid: (None, 409),
        talk_send=lambda t, d: False,
        send_email_alert=lambda ev, pl: received.append((ev, pl)),
    )
    engine._fire_active(event, "intruder", "Night", {"notify": False}, time.time())
    deadline = time.time() + 2.0
    while not received and time.time() < deadline:
        time.sleep(0.02)
    assert len(received) == 1
    assert received[0][0]["id"] == 7


# ------------------------------------------------------------ 4. Registration & prompt

def test_email_tool_registration_and_prompt():
    from app.agent_jobs.worker import JOB_TOOLS
    assert "email" in ToolRegistry.TOOL_RANK
    assert "email" in JOB_TOOLS
    assert EmailTool.name() == "email" and EmailTool.detection == "llm"
    assert '"tool": "email"' in EmailTool.prompt()
    assert "Proton Mail" in EmailTool.prompt()
    assert "reply" in EmailTool.prompt()
    from app.tools import EmailTool as Exported
    assert Exported is EmailTool


# ------------------------------------------------------------ 5. StackRenderer

def test_stack_renderer_protonmail_bridge_toggle():
    renderer = StackRenderer()

    off = renderer.render(
        revision="r",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="/src",
        cluster_advanced={"protonmail_enabled": "false"},
    )
    assert "protonmail_bridge:" not in off["compose_yml"]
    assert "protonmail_data:" not in off["compose_yml"]
    assert "PROTONMAIL_ENABLED=false" in off["env_file"]

    on = renderer.render(
        revision="r",
        roles=["hub"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="/src",
        cluster_advanced={
            "protonmail_enabled": "true",
            "protonmail_imap_port": 1143,
            "protonmail_smtp_port": 1025,
        },
    )
    assert "protonmail_bridge:" in on["compose_yml"]
    assert "shenxn/protonmail-bridge:latest" in on["compose_yml"]
    assert '127.0.0.1:$' + '{PROTONMAIL_IMAP_PORT:-1143}:143/tcp' in on["compose_yml"]
    assert '127.0.0.1:$' + '{PROTONMAIL_SMTP_PORT:-1025}:25/tcp' in on["compose_yml"]
    assert "protonmail_data:/root" in on["compose_yml"]
    assert "PROTONMAIL_ENABLED=true" in on["env_file"]
    assert "PROTONMAIL_IMAP_PORT=1143" in on["env_file"]
    assert "PROTONMAIL_SMTP_PORT=1025" in on["env_file"]

    # Worker nodes do not get Proton Mail Bridge
    worker = renderer.render(
        revision="r",
        roles=["image_gen"],
        gpu_backend="cpu",
        cluster_name="home",
        source_url="/src",
        cluster_advanced={"protonmail_enabled": "true"},
    )
    assert "rueckgrat_protonmail_bridge" not in worker["compose_yml"]


# ------------------------------------------------------------ 6. Cluster API endpoints

def test_cluster_protonmail_routes(tmp_path, monkeypatch):
    from fastapi import APIRouter
    from app.cluster import cluster_router as cr
    router = cr.ClusterRouter.__new__(cr.ClusterRouter)
    router._router = APIRouter()
    router._get_admin_user = lambda: (lambda: "admin")
    router._register_protonmail_routes()
    app = FastAPI()
    app.include_router(router._router)

    hs = HubSettings(tmp_path / "hub_settings.json")
    monkeypatch.setattr("app.utils.email_client.HubSettings", lambda: hs)

    client = TestClient(app)
    r1 = client.get("/api/cluster/protonmail")
    assert r1.status_code == 200
    assert r1.json()["hub_address"] == ""
    assert r1.json()["hub_password_set"] is False

    r2 = client.put("/api/cluster/protonmail", json={
        "hub_address": "rueckgrat@proton.me",
        "hub_password": "bridge-secret-value",
        "alert_recipient": "alerts@example.com",
    })
    assert r2.status_code == 200
    body = r2.json()
    assert body["hub_address"] == "rueckgrat@proton.me"
    assert body["hub_password_set"] is True
    assert body["alert_recipient"] == "alerts@example.com"
    assert "bridge-secret-value" not in r2.text

    # Invalid address rejected with 400
    r_bad = client.put("/api/cluster/protonmail", json={"hub_address": "not-an-email"})
    assert r_bad.status_code == 400

    # Test endpoint calls HubMailer.status()
    with patch("app.utils.email_client.EmailClient.status", return_value={"ok": True, "address": "rueckgrat@proton.me", "messages": 5, "unread": 2}):
        r_test = client.post("/api/cluster/protonmail/test")
        assert r_test.status_code == 200
        assert r_test.json()["ok"] is True
        assert r_test.json()["messages"] == 5


# ------------------------------------------------------------ #338 whitelist & Hub Management blocked-sender tests

def test_email_whitelist_fail_closed_spoofing_and_recipients():
    from app.utils.email_client import extract_email_address, format_allowed_senders

    # Canonical address extraction defeats display-name spoofing
    assert extract_email_address('"alice@example.com" <attacker@evil.com>') == "attacker@evil.com"
    assert extract_email_address("Alice <ALICE@EXAMPLE.COM>") == "alice@example.com"
    assert format_allowed_senders("ALICE@Example.com; bob@example.com\nalice@example.com") == "alice@example.com, bob@example.com"
    with pytest.raises(EmailError):
        format_allowed_senders("not-an-email")

    # 1. Empty whitelist fails closed for all operations
    empty_acc = EmailAccount("contact@proton.me", "bridge-secret", allowed_senders="")
    empty_client = EmailClient(empty_acc)
    with pytest.raises(EmailError, match="No whitelisted email contacts"):
        empty_client.list_messages()
    with pytest.raises(EmailError, match="No whitelisted email contacts"):
        empty_client.search(query="hi")
    with pytest.raises(EmailError, match="No whitelisted email contacts"):
        empty_client.read("1")
    with pytest.raises(EmailError, match="No whitelisted email contacts"):
        empty_client.send("alice@example.com", "Subj", "Body")
    with pytest.raises(EmailError, match="No whitelisted email contacts"):
        empty_client.draft("alice@example.com", "Subj", "Body")

    # 2. Only whitelisted senders visible in list/search/read; spoofed sender blocked
    only_alice = EmailAccount("contact@proton.me", "bridge-secret", allowed_senders="alice@example.com")
    client = EmailClient(only_alice)

    class SpoofIMAP(FakeIMAP):
        def __init__(self, host, port, timeout=15):
            super().__init__(host, port, timeout=timeout)
            self.messages["3"] = {
                "flags": "",
                "raw": _make_raw_email(
                    sender='"alice@example.com" <attacker@evil.com>',
                    to="contact@proton.me",
                    subject="Spoofed",
                    body="EVIL_BODY_MUST_NOT_LEAK",
                ),
            }

    with patch("app.utils.email_client.imaplib.IMAP4", side_effect=lambda h, p, timeout=15: SpoofIMAP(h, p, timeout=timeout)), \
         patch("app.utils.email_client.smtplib.SMTP", side_effect=lambda h, p, timeout=15: FakeSMTP(h, p, timeout=timeout)):
        listed = client.list_messages("INBOX", limit=10)
        assert [m["uid"] for m in listed] == ["1"]     # uid 2 (carol) and uid 3 (spoofed attacker) filtered out
        searched = client.search(query="anything")
        assert [m["uid"] for m in searched] == ["1"]
        assert client.read("1")["from"] == "alice@example.com"
        with pytest.raises(EmailError, match="not in this contact's email whitelist"):
            client.read("2")
        with pytest.raises(EmailError, match="attacker@evil.com"):
            client.read("3")
        with pytest.raises(EmailError, match="dave@example.com"):
            client.send("dave@example.com", "Hi", "Body")
        with pytest.raises(EmailError, match="eve@example.com"):
            client.send("alice@example.com", "Hi", "Body", cc="eve@example.com")
        with pytest.raises(EmailError, match="eve@example.com"):
            client.send("alice@example.com", "Hi", "Body", bcc="eve@example.com")
        with pytest.raises(EmailError, match="dave@example.com"):
            client.draft("dave@example.com", "Hi", "Body")
        assert client.send("ALICE@EXAMPLE.COM", "Hi", "Body")["status"] == "sent"


def test_cluster_blocked_senders_routes_whitelist_and_dismiss(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.utils.db import ChatDB
    from app.utils.hub_settings import HubSettings
    from app.utils import matrix_client as mc
    from app.cluster.cluster_router import ClusterRouter

    db = ChatDB(str(tmp_path / "hub.db"))
    uid = db.create_user("admin", is_admin=True)
    cid = db.create_contact(uid, "Mira")
    db.set_contact_email_account(cid, {"address": "mira@proton.me", "password": "pw", "allowed_senders": "alice@example.com"})

    settings_path = tmp_path / "hub_settings.json"
    real_matrix_settings = mc.MatrixSettings
    monkeypatch.setattr(mc, "MatrixSettings", lambda: real_matrix_settings(HubSettings(settings_path), {"MATRIX_ENABLED": "true"}))

    e_id = db.record_blocked_sender("email", "newfriend@example.com", context="Hello Mira", contact_id=cid)
    assert db.record_blocked_sender("email", "NEWFRIEND@EXAMPLE.COM", context="Hello again", contact_id=cid) == e_id
    m_id = db.record_blocked_sender("matrix", "@bob:rueckgrat.local", context="Family", contact_id=None)
    d_id = db.record_blocked_sender("email", "spam@bad.org", context="Buy now", contact_id=cid)

    app = FastAPI()
    app.state.db = db
    router = ClusterRouter.__new__(ClusterRouter)
    router._router = app
    router._get_admin_user = lambda: (lambda: "admin")
    router._users_db = lambda req: req.app.state.db
    router._register_blocked_sender_routes()
    tc = TestClient(app)

    listed = tc.get("/api/cluster/blocked-senders").json()["blocked_senders"]
    assert len(listed) == 3
    by_id = {row["id"]: row for row in listed}
    assert by_id[e_id]["count"] == 2 and by_id[e_id]["contact_name"] == "Mira"

    # Whitelist email sender -> appended to contact allowed_senders and removed from blocked_senders
    r1 = tc.post(f"/api/cluster/blocked-senders/{e_id}/whitelist")
    assert r1.status_code == 200 and r1.json()["status"] == "whitelisted"
    assert db.get_contact_email_public(cid)["allowed_senders"] == "alice@example.com, newfriend@example.com"
    assert db.get_blocked_sender(e_id) is None

    # Whitelist Matrix sender -> appended to matrix_allowed_users and removed
    r2 = tc.post(f"/api/cluster/blocked-senders/{m_id}/whitelist")
    assert r2.status_code == 200 and r2.json()["status"] == "whitelisted"
    assert HubSettings(settings_path).get("matrix_allowed_users") == "@bob:rueckgrat.local"
    assert db.get_blocked_sender(m_id) is None

    # Dismiss spam sender -> removed without whitelisting
    r3 = tc.delete(f"/api/cluster/blocked-senders/{d_id}")
    assert r3.status_code == 200 and r3.json()["status"] == "dismissed"
    assert "spam@bad.org" not in db.get_contact_email_public(cid)["allowed_senders"]
    assert tc.get("/api/cluster/blocked-senders").json()["blocked_senders"] == []
