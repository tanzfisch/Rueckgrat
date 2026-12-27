import json

from .surveillance_job import SurveillanceJob
from . import prompts
from app.utils.db import ChatDB

from app.common import get_logger, Utils
logger = get_logger()


class IncomingJob(SurveillanceJob):
    """#338/#339 a new email for a companion (kind db.EMAIL_KIND, EmailWatcher) or a new Matrix message for the companions
    (kind db.MATRIX_KIND, MatrixWatcher): the row's note is the email or message as JSON. like a camera event
    (SurveillanceJob) the companion gets what arrived and decides itself whether it tells the user (TASK_SILENT: no
    message), its message goes to the contact's latest conversation"""

    def note(self) -> dict:
        try:
            data = json.loads(self.row.get("note") or "{}")
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    def incoming_text(self) -> str:
        data = self.note()
        if self.row["kind"] == ChatDB.MATRIX_KIND:
            return "\n".join([f"ROOM: {data.get('room') or data.get('room_id', '')} ({data.get('room_id', '')})",
                              f"FROM: {data.get('sender', '')}", f"MESSAGE: {data.get('text', '')}"])
        lines = [f"FROM: {data.get('from', '')}", f"SUBJECT: {data.get('subject', '')}", f"UID: {data.get('uid', '')}"]
        if data.get("preview"):
            lines.append(f"PREVIEW: {data['preview']}")
        return "\n".join(lines)

    def _pass(self) -> dict:
        user_id, contact_id = self.row["user_id"], self.row["contact_id"]
        local = self.now.astimezone(self.tz)
        contact = self.db.get_contact_by_id(contact_id)
        name = Utils.get_nested_value(contact, ["identity", "name"], "")
        user_name = self.user_name(self.db, user_id)
        conversation = self._conversation(user_id, contact_id)
        self.tool_context = {"tool_registry": self.tool_registry, "db": self.db, "user_id": user_id, "contact_id": contact_id,
                             "conversation_id": conversation["id"], "user_name": user_name}
        matrix = self.row["kind"] == ChatDB.MATRIX_KIND
        values = {"name": name, "user_name": user_name, "local_time": local.strftime("%Y-%m-%d %H:%M"),
                  "weekday": local.strftime("%A"), "timezone": str(self.tz), "incoming": self.incoming_text(),
                  "what": "Matrix message" if matrix else "email", "tool": "matrix" if matrix else "email"}
        text = self.chat(self.persona_messages(contact, conversation, user_name, prompts.incoming_prompt(values)), 0.7).strip()
        silent = text.strip(" .\"'").upper() == prompts.TASK_SILENT
        if not text or silent:
            self.log["message"] = "silent: not worth telling" if text else "silent: no answer from the model"
            return {"result": "nothing to tell", "message_id": None}
        text = text[:4000]
        self._wait_for_reply(conversation["id"])
        message_id, _ = self.post_message(self.db, user_id, conversation["id"], text, name)
        self.log["message"] = f"sent #{message_id}"
        logger.info(f"incoming {self.row['kind']} contact {contact_id}: message {message_id}")
        return {"result": text[:2000], "message_id": message_id}
