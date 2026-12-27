from typing import Any, Callable, Dict, Optional

from .tool import Tool
from . import prompts
from app.utils.email_client import EmailAccount, EmailClient, EmailError, HubEmailSettings

from app.common import get_logger, MessageQueue
logger = get_logger()


class EmailTool(Tool):
    """#338 per-contact Proton Mail tool via Proton Mail Bridge (IMAP + SMTP).
    Strictly isolated: a contact can only access its own configured email account."""

    description = prompts.EMAIL_DESCRIPTION
    detection = "llm"
    question_llm = [
        "The user asks you to check, read, search, draft, send, reply to, organize, or delete emails "
        "(Proton Mail / inbox / mail folders). "
        "Yes: 'check my emails', 'any unread mail?', 'send an email to Alice about tomorrow', "
        "'draft a reply to that email', 'search my inbox for invoices', 'move that email to Archive', "
        "'delete that spam email'. "
        "No for Matrix chat rooms, taking notes, or reminders.",
    ]
    hub_email_settings: Optional[HubEmailSettings] = None
    client_factory: Optional[Callable[[EmailAccount], EmailClient]] = None

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str:
        return "email"

    @classmethod
    def _email_settings(cls) -> HubEmailSettings:
        return cls.hub_email_settings if cls.hub_email_settings is not None else HubEmailSettings()

    @classmethod
    def _make_client(cls, account: EmailAccount) -> EmailClient:
        if cls.client_factory is not None:
            return cls.client_factory(account)
        return EmailClient(account)

    def _contact_account(self) -> Optional[EmailAccount]:
        """strict contact isolation: only loads the active contact's own email account"""
        row = self.db.get_contact_email_account(self.contact_id)
        return self._email_settings().build_contact_account(row)

    def execute(self) -> None:
        action = str(self.tool_call.get("action") or "list").strip().lower()
        account = self._contact_account()
        if account is None or not account.configured():
            self.add_result({
                "tool": self.name(),
                "error": (
                    "This contact does not have a Proton Mail account configured yet. "
                    "Set this contact's Proton Mail address and Bridge password in the contact's profile settings."
                ),
            })
            return

        MessageQueue().send_status_message("checking email")
        try:
            text = self._run(self._make_client(account), action)
            self.add_result({"tool": self.name(), "text": text})
        except EmailError as e:
            logger.info(f"email {action}: {e}")
            self.add_result({"tool": self.name(), "error": str(e)})
        except Exception as e:
            logger.error(f"email {action} failed {repr(e)}")
            self.add_result({"tool": self.name(), "error": "the email request failed"})

    # ------------------------------------------------------------ actions

    def _run(self, client: EmailClient, action: str) -> str:
        call = self.tool_call
        folder = str(call.get("folder") or "INBOX").strip() or "INBOX"

        if action == "status":
            info = client.status()
            if not info.get("ok"):
                raise EmailError(info.get("error") or "email connection failed")
            return (
                f"Email connected as {info['address']} "
                f"(INBOX: {info['messages']} message(s), {info['unread']} unread)."
            )

        if action in ("folders", "list_folders"):
            names = client.folders()
            if not names:
                return "No folders found."
            return "Folders:\n" + "\n".join(f"- {name}" for name in names)

        if action in ("list", "inbox", "unread"):
            limit = int(call.get("limit") or 20)
            unread_only = bool(call.get("unread_only")) or action == "unread"
            items = client.list_messages(folder=folder, limit=limit, unread_only=unread_only)
            return self._format_summaries(items, folder)

        if action in ("search", "find"):
            limit = int(call.get("limit") or 20)
            items = client.search(
                query=str(call.get("query") or ""),
                sender=str(call.get("sender") or call.get("from") or ""),
                subject=str(call.get("subject") or ""),
                folder=folder,
                limit=limit,
            )
            return self._format_summaries(items, folder)

        if action in ("read", "get", "open"):
            uid = str(call.get("uid") or call.get("id") or "").strip()
            msg = client.read(uid=uid, folder=folder)
            lines = [
                f"UID: {msg['uid']} ({msg['folder']})",
                f"From: {msg['from']}",
                f"To: {msg['to']}",
            ]
            if msg.get("cc"):
                lines.append(f"Cc: {msg['cc']}")
            lines.append(f"Date: {msg['date']}")
            lines.append(f"Subject: {msg['subject']}")
            if msg.get("attachments"):
                lines.append("Attachments: " + ", ".join(msg["attachments"]))
            lines.append("")
            lines.append(msg.get("body") or "(empty body)")
            return "\n".join(lines)

        if action == "draft":
            res = client.draft(
                to=str(call.get("to") or ""),
                subject=str(call.get("subject") or ""),
                body=str(call.get("body") or call.get("text") or ""),
                cc=str(call.get("cc") or ""),
                folder=str(call.get("folder") or "Drafts").strip() or "Drafts",
            )
            return f"Saved draft to {res['to']} (subject: {res['subject']}) in {res['folder']}."

        if action == "send":
            res = client.send(
                to=str(call.get("to") or ""),
                subject=str(call.get("subject") or ""),
                body=str(call.get("body") or call.get("text") or ""),
                cc=str(call.get("cc") or ""),
                bcc=str(call.get("bcc") or ""),
            )
            return f"Sent email from {res['from']} to {res['to']} (subject: {res['subject']})."

        if action == "reply":
            uid = str(call.get("uid") or call.get("id") or "").strip()
            res = client.reply(
                uid=uid,
                body=str(call.get("body") or call.get("text") or ""),
                folder=folder,
                reply_all=bool(call.get("reply_all")),
            )
            return f"Replied to {res['to']} (subject: {res['subject']})."

        if action == "move":
            uid = str(call.get("uid") or call.get("id") or "").strip()
            dest = str(call.get("destination") or call.get("to_folder") or "").strip()
            res = client.move(uid=uid, destination=dest, folder=folder)
            return f"Moved message {res['uid']} from {res['from_folder']} to {res['to_folder']}."

        if action in ("mark_read", "read_flag"):
            uid = str(call.get("uid") or call.get("id") or "").strip()
            res = client.mark_read(uid=uid, folder=folder)
            return f"Marked message {res['uid']} in {res['folder']} as read."

        if action in ("mark_unread", "unread_flag"):
            uid = str(call.get("uid") or call.get("id") or "").strip()
            res = client.mark_unread(uid=uid, folder=folder)
            return f"Marked message {res['uid']} in {res['folder']} as unread."

        if action in ("delete", "trash", "remove"):
            uid = str(call.get("uid") or call.get("id") or "").strip()
            res = client.delete(uid=uid, folder=folder, permanent=bool(call.get("permanent")))
            if res.get("status") == "moved":
                return f"Moved message {res['uid']} to Trash."
            return f"Permanently deleted message {res['uid']} from {res['folder']}."

        raise EmailError(
            f"unknown email action '{action}'. Use one of: status, folders, list, search, read, "
            f"draft, send, reply, move, mark_read, mark_unread, delete."
        )

    @staticmethod
    def _format_summaries(items: list[dict], folder: str) -> str:
        if not items:
            return f"No messages found in {folder}."
        lines = [f"Messages in {folder} ({len(items)}):"]
        for item in items:
            flag = "[UNREAD] " if item.get("unread") else ""
            lines.append(
                f"- uid={item['uid']} {flag}{item['subject']} | from: {item['from']} | date: {item['date']}"
            )
        return "\n".join(lines)

    @classmethod
    def prompt(cls) -> str:
        return prompts.EMAIL_PROMPT
