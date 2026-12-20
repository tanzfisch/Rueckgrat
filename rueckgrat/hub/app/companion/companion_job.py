from datetime import datetime, timedelta

from app.agent_jobs.agent_job import AgentJob
from app.agent_jobs.worker import lookup
from . import prompts
from .outreach import Outreach
from app.maintenance.conversation_summary import ConversationSummaryTask
from .settings import CompanionSettings
from app.utils.clock import to_db, from_db, local_day, at_local, parse_hhmm

from app.common import get_logger, Utils
logger = get_logger()

# the tools a pass's lookup has: what the user told it before, a photo (when the settings allow photos), lookup and
# what it may show with its message (a poll or a map). not jobs, files, images or audio: those are for jobs the user asked for
ALWAYS_TOOLS = ("search_memory", "take_photo", "websearch", "fetch_url", "weather", "current_time",
                "date_calc", "calculate", "convert", "price_finder", "poll", "show_map", "share_file")

# the guardrails (message limits, quiet hours, rows per pass) come from the contact's settings: CompanionSettings
ROW_KINDS = ("event", "check_in", "news", "reflection")   # what a pass may put on the calendar, all one-off
SILENT_KINDS = ("planning",)
TIME_LIMIT = 5400   # seconds for one pass, not an agent job's DEFAULT_TIME_LIMIT: it runs on the scheduler's thread

def short(text, n: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 3] + "..."

def since_text(minutes: float | None) -> str:
    if minutes is None:
        return "never"
    if minutes < 90:
        return f"{int(minutes)} minutes ago"
    if minutes < 48 * 60:
        return f"{int(minutes // 60)} hours ago"
    return f"{int(minutes // (24 * 60))} days ago"

class CompanionJob(AgentJob):
    """one pass of a companion as an agent job: a calendar row fired. its one step: a Worker loop looks up what the pass
    needs (lookup), one decision call with what it found, then the answer is applied: calendar rows, maybe a message.
    the scheduler runs it on its own thread (run()) and re-arms or closes the row"""
    # it may take a photo and offer files of the contact's sandbox files (sent with its message), not make pictures, audio
    # or files: those are for jobs the user asked for. nor reset the sandbox: no one asked for it

    def __init__(self, row: dict, db, infrastructure, tool_registry, tz, now: datetime):
        super().__init__("companion", row["kind"], time_limit=TIME_LIMIT, infrastructure=infrastructure)
        self.row = row
        self.user_id = row["user_id"]   # status messages of its tool lookups and the push go to the contact's owner only
        self.db = db
        self.tool_registry = tool_registry
        self.tz = tz
        self.now = now
        self.outcome = None
        self.settings = None    # CompanionSettings of the contact, read at the start of the pass
        self.log = {}   # what this pass decided, short texts. the scheduler keeps it in companion_log (hub management)

    def step(self) -> bool:
        try:
            self.outcome = self.result = self._pass()
        except Exception as e:
            self.log["error"] = short(repr(e), 300)
            raise
        return True

    def _pass(self) -> dict:
        row, kind = self.row, self.row["kind"]
        user_id, contact_id = row["user_id"], row["contact_id"]
        local = self.now.astimezone(self.tz)

        contact = self.db.get_contact_by_id(contact_id)
        self.settings = CompanionSettings(contact)
        name = Utils.get_nested_value(contact, ["identity", "name"], "")
        user_name = self.user_name(self.db, user_id)
        conversation = self._conversation(user_id, contact_id)
        self.tool_context = {"tool_registry": self.tool_registry, "db": self.db, "user_id": user_id, "contact_id": contact_id,
                             "conversation_id": conversation["id"], "user_name": user_name}
        day_start, day_end = local_day(local)

        last_user = self.db.last_user_message_time(contact_id)
        user_minutes = (self.now - from_db(last_user)).total_seconds() / 60 if last_user else None
        sent_today = self.db.count_companion_messages(contact_id, day_start)

        values = {
            "name": name,
            "user_name": user_name,
            "local_time": local.strftime("%Y-%m-%d %H:%M"),
            "weekday": local.strftime("%A"),
            "timezone": str(self.tz),
            "since_user": since_text(user_minutes),
            "sent_today": sent_today,
            "calendar": self._calendar_text(contact_id, day_start, day_end) or "nothing yet",
            "last_reflection": self.db.last_companion_result(contact_id, "reflection") or "none",
            "messages": self._messages_text(conversation["id"]) or "none",
            "summary": conversation.get("summary") or "none",
            "note": row.get("note") or "",
            **self.settings.prompt_values(),
        }
        if kind == "planning":
            self.log["reflection"] = short(values["last_reflection"])
        found = self._lookup(kind, values) if self.tool_registry else ""
        messages = self.persona_messages(contact, conversation, user_name, prompts.task_prompt(kind, values, found))
        logger.info(f"companion pass {kind} contact {contact_id} prompt v{prompts.PROMPT_VERSION}")

        reply = self._ask(messages)
        if reply is None:
            self.log["error"] = "no usable answer from the model"
        reply = reply or {}

        added = self._add_calendar(reply.get("calendar"), contact_id)

        message_id, reason = None, "silent pass"
        if kind not in SILENT_KINDS:
            sent_recently = self.db.count_companion_messages(contact_id, to_db(self.now - timedelta(hours=self.settings.chattiness.min_hours))) > 0
            message_id, reason = self._maybe_message(reply.get("message"), user_id, conversation["id"], name, local, user_minutes, sent_today, sent_recently)

        result = str(reply.get("thoughts") or "").strip()[:2000]
        self.log["thoughts"] = short(result)
        self.log.setdefault("message", f"quiet: {reason}" if not message_id else "sent")
        logger.info(f"companion pass {kind} contact {contact_id}: {len(added)} rows, message {message_id} ({reason})")
        return {"result": result, "message_id": message_id, "reason": reason, "added": added}

    def _ask(self, messages: list) -> dict | None:
        content = self.chat(messages, 0.7)
        data = Utils.json_loads(content) if content else None
        return data if isinstance(data, dict) else None

    def _conversation(self, user_id: int, contact_id: int) -> dict:
        """the latest conversation with the contact, a new one if there is none"""
        conversations = self.db.get_conversations(user_id, contact_id)
        if conversations:
            return self.db.get_conversation(conversations[0]["id"])
        return self.db.get_conversation(self.db.create_conversation(user_id, contact_id))

    # ---------------------------------------------------------------- #319 which conversation a reach-out goes to

    def _choose_conversation(self, user_id: int, conversation_id: int, name: str, reach_out: str) -> tuple[int, bool]:
        """the companion reads the summaries of the contact's conversations and chooses where its reach-out goes:
        (conversation id, False) to continue one of them, (conversation_id, True) to start a new one.
        summaries that are not current are updated first. without a usable choice it stays in conversation_id, the
        contact's latest conversation, as before"""
        contact_id = self.row["contact_id"]
        conversations = self._contact_conversations(user_id, contact_id)
        if not any(c["summary"] or c["messages"] for c in conversations):
            return conversation_id, False    # nothing said with this contact yet: the (empty) latest conversation
        self._update_summaries(user_id, contact_id, conversations)

        lines = [prompts.CONVERSATION_LINE.format(
            id=c["id"], created=from_db(c["created_at"]).astimezone(self.tz).strftime("%Y-%m-%d"),
            title=f' "{c["title"]}"' if c["title"] and c["title"] != "..." else "",
            summary=" ".join((c["summary"] or "").split()) or self._recent_text(c["id"]) or prompts.CONVERSATION_NO_SUMMARY)
            for c in conversations]
        user_name = self.user_name(self.db, user_id)
        contact = self.db.get_contact_by_id(contact_id)
        task = prompts.conversation_choice_prompt({"name": name, "user_name": user_name, "reach_out": reach_out,
                                                   "conversations": "\n".join(lines)})
        answer = self._ask(self.persona_messages(contact, self.db.get_conversation(conversation_id), user_name, task)) or {}
        choice = answer.get("conversation")
        if isinstance(choice, str) and choice.strip().lower() == "new":
            if any(not c["messages"] for c in conversations if c["id"] == conversation_id):
                self.log["conversation"] = f"new conversation chosen, the latest #{conversation_id} is still empty: uses it"
                return conversation_id, False
            self.log["conversation"] = "new conversation"
            return conversation_id, True
        try:
            chosen = int(choice)
        except (TypeError, ValueError):
            chosen = None
        if chosen in [c["id"] for c in conversations]:
            self.log["conversation"] = f"continues #{chosen}"
            return chosen, False
        self.log["conversation"] = f"no usable choice ({short(choice, 40)!r}), stays in #{conversation_id}"
        return conversation_id, False

    def _contact_conversations(self, user_id: int, contact_id: int) -> list[dict]:
        """the contact's conversations, newest first: id, title, created_at, summary, and messages (does it have any)"""
        conversations = []
        for c in self.db.get_conversations(user_id, contact_id):
            full = self.db.get_conversation(c["id"]) or {}
            conversations.append({"id": c["id"], "title": c["title"], "created_at": c["created_at"],
                                  "summary": full.get("summary"), "messages": bool(self.db.get_messages_by_conversation(c["id"], 1))})
        return conversations

    def _update_summaries(self, user_id: int, contact_id: int, conversations: list[dict]):
        """brings the summaries of the contact's conversations up to date with the maintenance's own summary task.
        not current = no summary yet or messages newer than the summary (the maintenance's "stale"). a missing vector
        alone does not matter here, the decision reads the text"""
        stale = [item for item in self.db.conversations_to_summarize(user_id)
                 if item["contact_id"] == contact_id and item["stale"]]
        updated = []
        for item in stale:
            task = ConversationSummaryTask(item, self.db, self.infrastructure)
            try:
                task.execute()
            except Exception as e:
                logger.warning(f"companion {contact_id}: summary of conversation {item['id']} not updated {repr(e)}")
            updated.append(f"#{item['id']}: {task.get_result()['summary'].split(': ', 1)[-1]}")
            for c in conversations:
                if c["id"] == item["id"]:
                    c["summary"] = (self.db.get_conversation(c["id"]) or {}).get("summary")
        if updated:
            self.log["summaries"] = "updated " + ", ".join(updated)

    def _recent_text(self, conversation_id: int) -> str:
        """the last messages of a conversation whose summary could not be made, as its summary stand-in"""
        return self._messages_text(conversation_id).replace("\n", " ")

    def _messages_text(self, conversation_id: int) -> str:
        messages = self.db.get_messages_by_conversation(conversation_id, 10) or []
        return "\n".join(f'- {m["role"]}: {" ".join(m["content"].split())[:300]}' for m in messages)

    def _calendar_text(self, contact_id: int, start: str, end: str) -> str:
        lines = []
        for r in self.db.get_companion_day(contact_id, start, end):
            fired_today = r["fired_at"] and start <= r["fired_at"] < end
            at = from_db(r["fired_at"] if fired_today else r["due_at"]).astimezone(self.tz).strftime("%H:%M")
            note = f" - {r['note']}" if r["note"] else ""
            outcome = f" ({r['result'][:300]})" if fired_today and r["result"] else ("" if fired_today else " (planned)")
            lines.append(f"{at} {r['kind']}{note}{outcome}")
        return "\n".join(lines)

    def _lookup(self, kind: str, values: dict) -> str:
        """what the pass's lookup (worker.lookup on its intent: no jobs, images or memory writes) found, "" when it
        failed. a photo it took or files it offered are attached when it sends its message (_maybe_message)"""
        found, worker = lookup(self, prompts.intent(kind, values), ALWAYS_TOOLS, self.settings.excluded_tools, failed=False)
        if worker.calls:
            self.log["lookup"] = f"{', '.join(worker.called()) or 'no tools'} in {worker.calls} calls -> {short(found)}"
        return found

    def _add_calendar(self, items, contact_id: int) -> list[int]:
        """valid new rows only: ROW_KINDS, later today or tomorrow (max 36h ahead), no duplicates, capped by the settings"""
        added, plan = [], []
        local = self.now.astimezone(self.tz)
        for item in (items if isinstance(items, list) else [])[:self.settings.chattiness.max_rows]:
            if not isinstance(item, dict):
                continue
            entry = f"{short(item.get('kind'), 20)} {short(item.get('day'), 10)} {short(item.get('time'), 10)} {short(item.get('note'), 80)!r}"
            skipped = self._add_row(item, contact_id, local, added)
            plan.append(f"{entry}: {skipped or 'added'}")
            if skipped == "calendar full":
                logger.warning(f"companion {contact_id}: calendar full")
                break
        self.log["plan"] = plan   # [] = an empty plan
        return added

    def _add_row(self, item: dict, contact_id: int, local: datetime, added: list) -> str | None:
        """adds one planned row, else returns why not"""
        if item.get("kind") not in ROW_KINDS:
            return "unknown kind"
        at = parse_hhmm(item.get("time"))
        if not at:
            return "bad time"
        day = local.date() + timedelta(days=1 if item.get("day") == "tomorrow" else 0)
        due = at_local(day, at, self.tz)
        if not self.now < due <= self.now + timedelta(hours=36):
            return "not later today or tomorrow"
        if self.db.count_pending_companion_rows(contact_id) >= self.settings.chattiness.max_pending:
            return "calendar full"
        note = " ".join(str(item.get("note") or "").split())[:200]
        if self.db.has_companion_row(contact_id, to_db(due), item["kind"], note):
            return "duplicate"
        added.append(self.db.add_companion_row(contact_id, to_db(due), item["kind"], note))
        return None

    def _maybe_message(self, message, user_id: int, conversation_id: int, name: str, local: datetime,
                       user_minutes: float | None, sent_today: int, sent_recently: bool) -> tuple[int | None, str]:
        """holds both versions of the message (#167) until the user opens the contact or the window passes"""
        if not isinstance(message, dict):
            return None, "no message decision"
        if message.get("send") is not True:
            return None, f"model: {str(message.get('reason', ''))[:200]}"
        reach_out = str(message.get("reach_out") or message.get("text") or "").strip()[:1000]
        surprise = str(message.get("surprise") or "").strip()[:1000]
        if not surprise:
            surprise = reach_out
        if not reach_out:
            reach_out = surprise
        if not reach_out:
            return None, "empty text"
        allowed, reason = self.settings.may_message(local, user_minutes, sent_today, sent_recently)
        turns = self.get_turns()
        if allowed and turns and turns.busy(conversation_id):
            allowed, reason = False, "a reply is being made"
        if allowed and not self.db.is_companion(self.row["contact_id"]):
            allowed, reason = False, "switched off during the pass"
        if not allowed:
            self.log["message"] = f"quiet: {reason}, wanted to say {short(reach_out)!r}"
            return None, reason

        # #319 the companion reads the summaries of its conversations with the contact and chooses where the message goes
        target_id, new_conversation = self._choose_conversation(user_id, conversation_id, name, reach_out)
        turns = self.get_turns()
        if not new_conversation and target_id != conversation_id and turns and turns.busy(target_id):
            self.log["message"] = f"quiet: a reply is being made in conversation {target_id}, wanted to say {short(reach_out)!r}"
            return None, "a reply is being made"

        # #167 hold both versions; they are posted when the user opens the contact or the window passes
        message_id, reason = Outreach().hold(
            user_id, self.row["contact_id"], target_id, name, surprise, reach_out,
            self.settings.reach_window, now=self.now, source_id=self.row["id"], job_id=self.job_id,
            attachments=self.attachments or None, held_data=self.held_data or None, new_conversation=new_conversation)
        if message_id:
            self.log["message"] = f"sent #{message_id} (surprise, contact was open): {short(surprise)!r}"
            return message_id, "sent"
        self.log["message"] = (f"held until {self.now + self.settings.reach_window:%Y-%m-%d %H:%M} UTC: "
                               f"surprise {short(surprise)!r}, reach_out {short(reach_out)!r}")
        return None, reason
