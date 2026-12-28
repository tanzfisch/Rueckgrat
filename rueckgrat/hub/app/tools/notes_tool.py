from typing import Any, Dict, Optional
from .tool import Tool
from . import prompts
from app.utils.user_notes import UserNotes, NoteError, NoteNotFound

from app.common import get_logger, MessageQueue
logger = get_logger()

BOOKMARK_CHARS = 4000       # of a bookmarked message when the call gives no quote


class NotesTool(Tool):
    """#289 notes, lists and bookmarks the user asks a contact to keep (UserNotes), shown in the Chat app's Notes page"""
    description = prompts.NOTES_DESCRIPTION
    detection = "llm"
    question_llm = [
        "The user explicitly asks you to write something down as a note, list, or bookmark for later: take a note, "
        "start a list (shopping list, to-do list), add to, check off, change or read such a list or note, or bookmark what was just said. "
        "Yes: 'start a new shopping list', 'add tomatoes to the list', 'please take a note that I need to go to the bank', "
        "'erstelle eine Notiz', 'schreib Tomaten auf die Einkaufsliste', 'crea una nota titulada Ideas de viaje', "
        "'bookmark what you just said', 'what is on my shopping list?'. "
        "No when the user asks you to remember a personal fact, preference, or habit about them "
        "('remember that my favorite coffee is flat white', 'Bitte merk dir, dass mein Lieblingskaffee Flat White ist', "
        "'recuerda que prefiero el café solo', 'retiens que j\'aime le thé'), "
        "no for a reminder or alarm at a later time, and no for writing a downloadable document or file.",
    ]
    notes: UserNotes = None

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str:
        return "notes"

    @classmethod
    def user_notes(cls, db) -> UserNotes:
        """the hub's UserNotes, one of its own without a hub (tests)"""
        return cls.notes if cls.notes is not None else UserNotes(db)

    def execute(self) -> None:
        action = str(self.tool_call.get("action") or "create").strip().lower()
        MessageQueue().send_status_message("looking at the notes")
        try:
            text = self._run(self.user_notes(self.db), action)
            self.add_result({"tool": self.name(), "text": text})
        except (NoteError, NoteNotFound) as e:
            logger.info(f"notes {action}: {e}")
            self.add_result({"tool": self.name(), "error": str(e)})
        except Exception as e:
            logger.error(f"notes {action} failed {repr(e)}")
            self.add_result({"tool": self.name(), "error": "the notes could not be handled"})

    # ------------------------------------------------------------ the call

    def _run(self, notes: UserNotes, action: str) -> str:
        call, user_id = self.tool_call, self.get_user_id()
        kind = str(call.get("kind") or "").strip().lower() or None
        if action in ("create", "new", "start", "note", "bookmark", "write"):
            return self._create(notes, action, kind)
        if action in ("list", "show", "read", "get", "view"):
            return self._read(notes, kind)
        if action in ("search", "find"):
            return self._search(notes, kind)
        if action in ("add", "add_item", "add_items", "put") and not self.tool_call.get("id") and not self.tool_call.get("title") \
                and notes.latest_list(self.get_user_id(), self.contact_id) is None and kind in (None, "list"):
            # "add tomatoes to the list" before any list exists: start one with them
            items = self.tool_call.get("items")
            if items is None:
                items = self.tool_call.get("item") or self.tool_call.get("content") or self.tool_call.get("text")
            entry = notes.create(self.get_user_id(), self.contact_id, "list", None, None, items, None, None, self.get_conversation_id())
            return prompts.NOTES_CREATED_PART.format(entry=notes.describe(entry))
        entry = self._entry(notes, action, kind)
        if action in ("add", "add_item", "add_items", "put"):
            if entry["kind"] == "list":
                items = call.get("items") if call.get("items") is not None else (call.get("item") or call.get("content") or call.get("text"))
                return prompts.NOTES_LIST_CHANGED_PART.format(entry=notes.describe(notes.add_items(user_id, entry["id"], items)))
            text = call.get("content") or call.get("text") or call.get("item")
            if not text:
                raise NoteError("nothing to add")
            return prompts.NOTES_CHANGED_PART.format(entry=notes.describe(notes.edit(user_id, entry["id"], append=text)))
        if action in ("append",):
            text = call.get("content") or call.get("text")
            if not text:
                raise NoteError("nothing to add")
            return prompts.NOTES_CHANGED_PART.format(entry=notes.describe(notes.edit(user_id, entry["id"], append=text)))
        if action in ("check", "tick", "done", "check_off", "uncheck", "untick"):
            checked = action not in ("uncheck", "untick")
            changed = notes.set_checked(user_id, entry["id"], checked, call.get("item"), call.get("item_id"))
            return prompts.NOTES_LIST_CHANGED_PART.format(entry=notes.describe(changed))
        if action in ("remove", "remove_item", "delete_item"):
            if entry["kind"] == "list" and (call.get("item") or call.get("item_id")):
                changed = notes.remove_item(user_id, entry["id"], call.get("item"), call.get("item_id"))
                return prompts.NOTES_LIST_CHANGED_PART.format(entry=notes.describe(changed))
            return prompts.NOTES_DELETED_PART.format(entry=notes.describe(notes.delete(user_id, entry["id"])))
        if action in ("update", "edit", "change", "rename"):
            content = call.get("content") if call.get("content") is not None else call.get("text")
            changed = notes.edit(user_id, entry["id"], call.get("title"), content, call.get("tags"), call.get("append"))
            if entry["kind"] == "list" and call.get("items"):
                changed = notes.add_items(user_id, entry["id"], call.get("items"))
            return prompts.NOTES_CHANGED_PART.format(entry=notes.describe(changed))
        if action in ("delete", "clear", "discard"):
            return prompts.NOTES_DELETED_PART.format(entry=notes.describe(notes.delete(user_id, entry["id"])))
        raise NoteError(prompts.NOTES_UNKNOWN_ACTION_PART.format(action=action))

    def _create(self, notes: UserNotes, action: str, kind: Optional[str]) -> str:
        call = self.tool_call
        if action == "bookmark" or kind in ("bookmark", "bookmarks"):
            kind = "bookmark"
        elif action == "start" or kind in ("list", "lists", "checklist", "todo") or call.get("items"):
            kind = "list"
        else:
            kind = "note"
        content = call.get("content") if call.get("content") is not None else call.get("text")
        source = call.get("source")
        if kind == "bookmark" and not str(content or "").strip():
            content, said_by = self._last_said()
            source = source or said_by
        if kind == "note" and not str(content or "").strip() and call.get("title"):
            content, title = call.get("title"), None
        else:
            title = call.get("title")
        user_id = self.get_user_id()
        existing = notes.find_by_title(user_id, self.contact_id, kind, title) if title else None
        if existing is not None:
            if kind == "list":
                items = call.get("items") if call.get("items") is not None else content
                changed = notes.add_unique_items(user_id, existing["id"], items) if items else existing
                return prompts.NOTES_LIST_CHANGED_PART.format(entry=notes.describe(changed))
            text = str(content or "").strip()
            if text and text not in (existing.get("content") or ""):
                changed = notes.edit(user_id, existing["id"], tags=call.get("tags"), append=text)
                return prompts.NOTES_CHANGED_PART.format(entry=notes.describe(changed))
            return prompts.NOTES_CHANGED_PART.format(entry=notes.describe(existing))
        entry = notes.create(user_id, self.contact_id, kind, title, content, call.get("items"),
                             call.get("tags"), source, self.get_conversation_id())
        return prompts.NOTES_CREATED_PART.format(entry=notes.describe(entry))

    def _last_said(self) -> tuple[str, str]:
        """the last message of the conversation before the user's request, and who said it"""
        messages = self.db.get_messages_by_conversation(self.get_conversation_id(), 10) or []
        for message in reversed(messages):
            if message["role"] in ("assistant", "user") and str(message["content"] or "").strip():
                if message["role"] == "user" and message is messages[-1]:
                    continue    # the request itself
                who = "you" if message["role"] == "assistant" else "the user"
                return str(message["content"]).strip()[:BOOKMARK_CHARS], f"said by {who}"
        raise NoteError("there is nothing said yet to bookmark")

    def _read(self, notes: UserNotes, kind: Optional[str]) -> str:
        user_id = self.get_user_id()
        if self.tool_call.get("id") not in (None, ""):
            return notes.describe(self._entry(notes, "read", kind))
        if self.tool_call.get("title") and not kind:
            found = self._by_title(notes, None)
            if found:
                return "\n".join(notes.describe(entry) for entry in found)
        entries = notes.list(user_id, self.contact_id, kind)
        if not entries:
            return prompts.NOTES_NONE_PART
        return prompts.NOTES_LIST_PART.format(entries="\n".join(notes.describe(entry) for entry in entries))

    def _search(self, notes: UserNotes, kind: Optional[str]) -> str:
        query = self.tool_call.get("query") or self.tool_call.get("text") or self.tool_call.get("title")
        if not str(query or "").strip():
            raise NoteError("what should be searched for?")
        entries = notes.list(self.get_user_id(), self.contact_id, kind, str(query))
        if not entries:
            return prompts.NOTES_NOTHING_FOUND_PART.format(query=query)
        return prompts.NOTES_FOUND_PART.format(query=query, entries="\n".join(notes.describe(entry) for entry in entries))

    def _by_title(self, notes: UserNotes, kind: Optional[str]) -> list[dict]:
        title = " ".join(str(self.tool_call.get("title") or "").split()).lower()
        if not title:
            return []
        entries = notes.list(self.get_user_id(), self.contact_id, kind)
        exact = [entry for entry in entries if entry["title"].lower() == title]
        return exact or [entry for entry in entries if title in entry["title"].lower()]

    def _entry(self, notes: UserNotes, action: str, kind: Optional[str]) -> dict:
        """the entry the call means: its id, else its title, else for a list action the list changed last"""
        user_id = self.get_user_id()
        given = self.tool_call.get("id")
        if given not in (None, ""):
            try:
                note_id = int(str(given).strip().lstrip("#"))
            except ValueError:
                raise NoteError(prompts.NOTES_NO_ID_PART)
            entry = notes.get(user_id, note_id)
            if entry["contact_id"] != self.contact_id:
                raise NoteNotFound(f"#{note_id} is not one of yours, it is on the notes page of the app")
            return entry
        found = self._by_title(notes, kind if kind in ("note", "list", "bookmark") else None)
        if len(found) > 1:
            raise NoteError("several match that title: " + ", ".join(f"#{e['id']} {e['title']}" for e in found))
        if found:
            return found[0]
        if self.tool_call.get("title"):
            raise NoteNotFound(f"there is no note, list or bookmark called '{self.tool_call.get('title')}'")
        list_action = action in ("add", "add_item", "add_items", "put", "check", "tick", "done", "check_off",
                                 "uncheck", "untick", "remove", "remove_item", "delete_item") or kind == "list"
        if list_action:
            latest = notes.latest_list(user_id, self.contact_id)
            if latest is None:
                raise NoteNotFound("there is no list yet, start one first")
            return latest
        if action in ("read", "show", "get", "view", "list"):
            raise NoteError(prompts.NOTES_NO_ID_PART)
        entries = notes.list(user_id, self.contact_id, kind if kind in ("note", "bookmark") else None)
        if len(entries) == 1:
            return entries[0]
        raise NoteError(prompts.NOTES_NO_ID_PART)

    @classmethod
    def prompt(cls, entries: str = "") -> str:
        return prompts.NOTES_PROMPT.format(entries=entries)

    @classmethod
    def prompt_for(cls, user_id: int, contact_id: int, conversation_id: int, loop: bool = False) -> str:
        """the prompt with the contact's entries, so a change knows their ids and titles"""
        if cls.notes is None:
            return cls.prompt()
        try:
            listed = "\n".join(prompts.NOTES_LINE.format(entry=cls.notes.describe(e).splitlines()[0])
                               for e in cls.notes.list(user_id, contact_id)) or "  none"
        except Exception as e:
            logger.warning(f"notes of contact {contact_id} not listed {repr(e)}")
            return cls.prompt()
        return cls.prompt(prompts.NOTES_ENTRIES_PART.format(entries=listed))
