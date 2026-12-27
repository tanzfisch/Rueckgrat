from typing import Any, Dict, Optional
from .tool import Tool
from . import prompts
from app.utils.matrix_client import MatrixClient, MatrixError, DEFAULT_LIMIT

from app.common import get_logger, MessageQueue
logger = get_logger()

STATUS_ACTIONS = ("status", "check")
LIST_ACTIONS = ("list_rooms", "rooms", "list", "joined_rooms")
READ_ACTIONS = ("read", "read_messages", "messages", "recent", "show")
SEND_ACTIONS = ("send", "send_message", "post", "write")
CREATE_ACTIONS = ("create", "create_room", "new_room")
JOIN_ACTIONS = ("join", "join_room")
INVITE_ACTIONS = ("invite", "invite_user")


class MatrixTool(Tool):
    """#339 Matrix as an extra tool: sends and reads messages, lists, creates and joins rooms and invites people on the
    Matrix homeserver the hub uses (MatrixClient). no incoming bridge: Matrix messages never start a chat turn"""
    description = prompts.MATRIX_DESCRIPTION
    detection = "llm"
    question_llm = [
        "The user asks to do something on Matrix: send or post a message to a Matrix room, read recent Matrix messages, "
        "list the Matrix rooms, create or join a Matrix room, or invite someone on Matrix. "
        "Yes: 'post this to the family room on Matrix', 'what are the latest messages in Matrix?', 'create a Matrix room "
        "called Garden', 'invite @bob:rueckgrat.local to the Matrix room'. "
        "No for messages in this chat, email, and for notes or lists.",
    ]
    client: Optional[MatrixClient] = None    # tests put their own here

    @classmethod
    def name(cls) -> str:
        return "matrix"

    def runs_detached(self) -> bool:
        """the reply has to know whether the message was sent"""
        return False

    @classmethod
    def matrix_client(cls) -> MatrixClient:
        return cls.client if cls.client is not None else MatrixClient()

    @staticmethod
    def _text(call: Dict[str, Any], *keys: str) -> str:
        for key in keys:
            value = call.get(key)
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return str(value)
        return ""

    @staticmethod
    def _bool(value) -> bool:
        if isinstance(value, bool):
            return value
        return str(value or "").strip().lower() in ("true", "1", "yes", "on", "direct")

    def execute(self) -> None:
        call = self.tool_call
        action = str(call.get("action") or "").strip().lower()
        if not action:
            action = "send" if self._text(call, "text", "message", "body") else "status"
        MessageQueue().send_status_message("talking to Matrix")
        try:
            result = self._run(self.matrix_client(), action)
        except MatrixError as e:
            logger.info(f"matrix {action}: {e}")
            self.add_result({"tool": self.name(), "error": str(e),
                             "text": prompts.MATRIX_FAILED_PART.format(reason=e)})
            return
        except Exception as e:
            logger.error(f"matrix {action} failed {repr(e)}")
            self.add_result({"tool": self.name(), "error": type(e).__name__,
                             "text": prompts.MATRIX_FAILED_PART.format(reason=type(e).__name__)})
            return
        self.add_result({"tool": self.name(), **result})

    def _run(self, client: MatrixClient, action: str) -> Dict[str, Any]:
        call = self.tool_call
        room = self._text(call, "room", "room_id", "alias", "channel")
        if action in STATUS_ACTIONS:
            status = client.status()
            if not status["enabled"]:
                raise MatrixError("Matrix is not enabled. Switch on the Matrix homeserver in Cluster Setup and deploy, "
                                  "or enter the URL of a Matrix homeserver there")
            if status["error"] and not status["reachable"]:
                raise MatrixError(status["error"])
            if not status["configured"]:
                text = prompts.MATRIX_NOT_CONFIGURED_PART.format(homeserver=status["homeserver"])
            elif status["error"]:
                raise MatrixError(status["error"])
            else:
                text = prompts.MATRIX_STATUS_PART.format(homeserver=status["homeserver"], user=status["user_id"],
                                                         rooms=status["rooms"])
            return {"homeserver": status["homeserver"], "user_id": status["user_id"], "rooms": status["rooms"],
                    "text": text}
        if action in LIST_ACTIONS:
            rooms = client.list_rooms()
            if not rooms:
                return {"rooms": [], "text": prompts.MATRIX_NO_ROOMS_PART}
            lines = [prompts.MATRIX_ROOM_LINE.format(name=r["name"] or "(no name)", alias=f" {r['alias']}" if r["alias"] else "",
                                                     room_id=r["room_id"]) for r in rooms]
            return {"rooms": rooms, "text": prompts.MATRIX_ROOMS_PART.format(rooms="\n".join(lines))}
        if action in READ_ACTIONS:
            read = client.read_messages(room, call.get("limit", DEFAULT_LIMIT))
            if not read["messages"]:
                return {**read, "text": prompts.MATRIX_NO_MESSAGES_PART.format(room=read["room"])}
            lines = [prompts.MATRIX_MESSAGE_LINE.format(time=m["time"], sender=m["sender_name"], body=m["body"])
                     for m in read["messages"]]
            return {**read, "text": prompts.MATRIX_MESSAGES_PART.format(room=read["room"], messages="\n".join(lines))}
        if action in SEND_ACTIONS:
            sent = client.send_message(room, self._text(call, "text", "message", "body", "content"))
            return {**sent, "text": prompts.MATRIX_SENT_PART.format(room=sent["room"])}
        if action in CREATE_ACTIONS:
            created = client.create_room(self._text(call, "name", "room", "title"),
                                         call.get("invite") if call.get("invite") is not None else call.get("users"),
                                         self._bool(call.get("direct", call.get("is_direct"))))
            invited = prompts.MATRIX_INVITED_PART.format(users=", ".join(created["invited"])) if created["invited"] else ""
            return {**created, "text": prompts.MATRIX_CREATED_PART.format(room=created["room"], room_id=created["room_id"],
                                                                          invited=invited)}
        if action in JOIN_ACTIONS:
            joined = client.join_room(room)
            return {**joined, "text": prompts.MATRIX_JOINED_PART.format(room=joined["room"])}
        if action in INVITE_ACTIONS:
            invited = client.invite_user(room, self._text(call, "user_id", "user", "invite"))
            return {**invited, "text": prompts.MATRIX_INVITE_SENT_PART.format(user=invited["user_id"], room=invited["room"])}
        raise MatrixError(prompts.MATRIX_UNKNOWN_ACTION_PART.format(action=action))

    @classmethod
    def prompt(cls) -> str:
        return prompts.MATRIX_PROMPT
