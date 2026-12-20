import time
from datetime import datetime

from .companion_job import CompanionJob
from .settings import CompanionSettings
from .task_job import TaskJob
from . import prompts
from app.tools.take_photo_tool import TakePhotoTool
from app.utils.camera_broker import AUDIO_KINDS

from app.common import get_logger, Utils
logger = get_logger()


class SurveillanceJob(TaskJob):
    """#273 a camera event for a companion that hears of them (companion_settings.surveillance_events): CameraBroker._notify
    adds its calendar row (kind SURVEILLANCE_KIND, note "<event id>: <message>"). the companion gets what was seen, where,
    who with their group, its category (#294 the alarm rules'; not important: nothing, CameraBroker._notify makes no row)
    (a camera feed that was interrupted for its camera's grace time: for how long, even while it goes on) and decides
    itself whether it tells the user
    (TASK_SILENT: no message). its quiet hours count except for a critical event, its chattiness does not. the event's snapshot goes with the message
    when the event kept it (its faces' groups log images) and the companion may send photos. like a user's task (TaskJob)
    it waits for a reply being made, its message goes to the contact's latest conversation"""

    def __init__(self, row: dict, db, infrastructure, tool_registry, tz, now: datetime):
        super().__init__(row, db, infrastructure, tool_registry, tz, now, now)

    def event_id(self) -> int | None:
        """the camera event of the row's note, None for a note without one"""
        head = str(self.row.get("note") or "").partition(":")[0]
        return int(head) if head.isdigit() else None

    def _pass(self) -> dict:
        user_id, contact_id = self.row["user_id"], self.row["contact_id"]
        local = self.now.astimezone(self.tz)
        contact = self.db.get_contact_by_id(contact_id)
        settings = CompanionSettings(contact)
        event = self.db.get_camera_event(self.event_id()) if self.event_id() is not None else None
        if event is None:
            self.log["message"] = "quiet: the camera event is gone"
            return {"result": "the camera event is gone", "message_id": None}
        category = self.db.camera_event_category(event)
        if category == "not_important":
            self.log["message"] = "quiet: not important"      # #316 by the alarm rules now (a row from before, a rule changed)
            return {"result": "not important", "message_id": None}
        if category != "critical" and settings.is_quiet(local):     # a critical event gets through the quiet hours
            self.log["message"] = "quiet: quiet hours"
            return {"result": "quiet hours", "message_id": None}

        name = Utils.get_nested_value(contact, ["identity", "name"], "")
        user_name = self.user_name(self.db, user_id)
        conversation = self._conversation(user_id, contact_id)
        self.tool_context = {"tool_registry": self.tool_registry, "db": self.db, "user_id": user_id, "contact_id": contact_id,
                             "conversation_id": conversation["id"], "user_name": user_name}
        values = {"name": name, "user_name": user_name, "local_time": local.strftime("%Y-%m-%d %H:%M"),
                  "weekday": local.strftime("%A"), "timezone": str(self.tz), "event": self.event_text(event)}
        text = self.chat(self.persona_messages(contact, conversation, user_name, prompts.surveillance_prompt(values)), 0.7).strip()
        if not text or text.strip(" .\"'").upper() == prompts.TASK_SILENT:
            self.log["message"] = "silent: not worth telling" if text else "silent: no answer from the model"
            return {"result": "nothing to tell", "message_id": None}
        text = text[:4000]

        if event["image_key"] and settings.photos:
            self.attachments = [{"tool": TakePhotoTool.name(), "name": event["image_key"]}]
        self._wait_for_reply(conversation["id"])
        message_id, pushed = self.post_message(self.db, user_id, conversation["id"], text, name)
        if self.attachments and self.tool_registry:
            self.tool_registry.attach_held(self.db, user_id, conversation["id"], message_id, self.attachments, push=pushed)
        self.log["message"] = f"sent #{message_id}{', with the snapshot' if self.attachments else ''}"
        logger.info(f"surveillance event {event['id']} contact {contact_id}: message {message_id}")
        return {"result": text[:2000], "message_id": message_id}

    def event_text(self, event: dict) -> str:
        """the event as the companion's prompt says it: what happened where in one line (SUMMARY: "Fire detected on
        Barn"), the camera, when, what (heard, for a sound), who (their group), how many people at once, which animals
        and its category (#294 the alarm rules': critical, important, normal, not important)"""
        camera = (self.db.get_camera(event["camera_id"]) or {}).get("name") or f"camera {event['camera_id']}"
        seen = datetime.fromtimestamp(event["started_at"], self.tz).strftime("%H:%M")
        people = [f"{face['name']} (group: {face['group']})" if face["group"] else
                  (f"{face['name']} (no group)" if face["name"] else "an unknown person") for face in event["faces"]]
        message = event["message"] or event["kind"]
        lines = [f"SUMMARY: {message[:1].upper()}{message[1:]} on {camera}", f"CAMERA: {camera}", f"TIME: {seen}",
                 f"{'HEARD' if event['kind'] in AUDIO_KINDS else 'SEEN'}: {event['kind']} ({event['message']})"]
        if people:
            lines.append(f"PEOPLE: {', '.join(people)}")
        if (event.get("person_count") or 0) > 1:
            lines.append(f"PEOPLE AT ONCE: {event['person_count']}")
        animals = sorted({box.get("label", "animal") for box in event.get("boxes", []) if box.get("kind") == "animal"})
        if animals:
            lines.append(f"ANIMALS: {', '.join(animals)}")
        if event.get("transcript"):
            lines.append(f"SAID: {event['transcript']}")     # #301 what was said in the clip's sound
        if event["kind"] == "fire":
            lines.append("FIRE: " + ", ".join(sorted({box.get("label", "fire") for box in event.get("boxes", [])}) or ["fire"]))
        if event["kind"] in ("feed_interrupted", "camera_down"):
            minutes = ((event["ended_at"] or time.time()) - event["started_at"]) / 60
            lines.append(f"INTERRUPTED FOR: {minutes:.0f} min{'' if event['ended_at'] else ' and still going on'}")
        lines.append(f"CATEGORY: {self.db.camera_event_category(event).replace('_', ' ')}")     # #294 from alarm rules
        return "\n".join(lines)

    _conversation = CompanionJob._conversation      # the contact's latest conversation, a new one if there is none
