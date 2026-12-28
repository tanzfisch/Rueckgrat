from __future__ import annotations
"""#289 the user's notes, lists and bookmarks: what a contact wrote down for the user when asked to take a note, start
or keep a list (a shopping list, a to-do list) or bookmark something said in the chat. an entry belongs to the user and
the contact it was made with, like the contact's memories. the notes tool and the /notes routes share this class: its
checks and limits are the same for both"""
from app.common import get_logger
logger = get_logger()

KINDS = ("note", "list", "bookmark")
MAX_TITLE = 200
MAX_CONTENT = 20000
MAX_ITEM = 500
MAX_TAGS = 200
MAX_ENTRIES = 500       # per contact
MAX_ITEMS = 300         # per list


class NoteError(ValueError):
    """a note, list or bookmark that can not be made or changed, the message says why in words for the user"""


class NoteNotFound(LookupError):
    """no note, list, bookmark or item of the user with that id"""


def _flag(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "yes", "1", "on", "checked", "done")
    return bool(value)


class UserNotes:
    """the notes, lists and bookmarks of a user's contacts, stored by ChatDB (notes, note_items)"""

    def __init__(self, db):
        self._db = db

    # ------------------------------------------------------------ checks

    @staticmethod
    def _kind(kind, default: str = "note") -> str:
        kind = str(kind or default).strip().lower()
        kind = {"notes": "note", "lists": "list", "checklist": "list", "todo": "list", "bookmarks": "bookmark"}.get(kind, kind)
        if kind not in KINDS:
            raise NoteError(f"'{kind}' is no kind: note, list or bookmark")
        return kind

    @staticmethod
    def _line(value, limit: int, what: str) -> str:
        text = " ".join(str(value or "").split())
        if len(text) > limit:
            raise NoteError(f"the {what} is too long (max {limit} characters)")
        return text

    @staticmethod
    def _content(value) -> str:
        text = str(value or "").strip()
        if len(text) > MAX_CONTENT:
            raise NoteError(f"the text is too long (max {MAX_CONTENT} characters)")
        return text

    @classmethod
    def _items(cls, items) -> list[str]:
        """the item texts of a call: a list of strings, or one string with one item per line or comma"""
        if items is None:
            return []
        if isinstance(items, str):
            items = [part for line in items.splitlines() for part in line.split(",")] if "\n" in items or "," in items else [items]
        if not isinstance(items, (list, tuple)):
            items = [items]
        cleaned = []
        for item in items:
            if isinstance(item, dict):
                item = item.get("text") or item.get("item")
            text = cls._line(item, MAX_ITEM, "item")
            if text.startswith(("- ", "* ")):
                text = text[2:].strip()
            if text:
                cleaned.append(text)
        return cleaned

    def _own_contact(self, user_id: int, contact_id: int) -> None:
        if not any(row["id"] == contact_id for row in map(dict, self._db.get_contacts(user_id) or [])):
            raise NoteNotFound("that contact is not one of yours")

    # ------------------------------------------------------------ reading

    def list(self, user_id: int, contact_id: int | None = None, kind: str | None = None, query: str | None = None) -> list[dict]:
        """the user's entries, newest change first, each with its items (lists) and contact_name"""
        kind = self._kind(kind) if kind else None
        query = " ".join(str(query or "").split()) or None
        return self._db.get_notes(user_id, contact_id, kind, query)

    def get(self, user_id: int, note_id: int) -> dict:
        found = self._db.get_notes(user_id, note_id=note_id)
        if not found:
            raise NoteNotFound(f"there is no note, list or bookmark #{note_id}")
        return found[0]

    def latest_list(self, user_id: int, contact_id: int) -> dict | None:
        """the contact's list changed last, None without one"""
        lists = self.list(user_id, contact_id, "list")
        return lists[0] if lists else None

    def find_by_title(self, user_id: int, contact_id: int, kind: str, title) -> dict | None:
        """the contact's entry of the same kind with the exact same title (case-insensitive), None without one"""
        normalized = self._line(title, MAX_TITLE, "title").lower()
        if not normalized:
            return None
        for entry in self.list(user_id, contact_id, self._kind(kind)):
            if entry["title"].lower() == normalized:
                return entry
        return None

    # ------------------------------------------------------------ writing

    def create(self, user_id: int, contact_id: int, kind: str = "note", title=None, content=None, items=None,
               tags=None, source=None, conversation_id: int | None = None) -> dict:
        kind = self._kind(kind)
        title = self._line(title, MAX_TITLE, "title")
        content = self._content(content)
        tags = self._line(tags if not isinstance(tags, (list, tuple)) else ", ".join(map(str, tags)), MAX_TAGS, "tags")
        source = self._line(source, MAX_TITLE, "source")
        texts = self._items(items)
        if kind == "list" and not texts and content:
            texts, content = self._items(content), ""
        if kind != "list" and not content and not title:
            raise NoteError("the note is empty" if kind == "note" else "the bookmark is empty")
        if kind == "list" and not title and not texts:
            title = "list"
        self._own_contact(user_id, contact_id)
        if len(self.list(user_id, contact_id)) >= MAX_ENTRIES:
            raise NoteError(f"this contact already has {MAX_ENTRIES} notes, lists and bookmarks, delete some first")
        note_id = self._db.add_note(user_id, contact_id, kind, title, content, tags, source, conversation_id)
        if note_id is None:
            raise NoteNotFound("that contact is not one of yours")
        if texts:
            self._add_items(note_id, texts)
        return self.get(user_id, note_id)

    def edit(self, user_id: int, note_id: int, title=None, content=None, tags=None, append=None) -> dict:
        """changes the given fields of an entry, append adds text at the end of its content"""
        entry = self.get(user_id, note_id)
        title = entry["title"] if title is None else self._line(title, MAX_TITLE, "title")
        content = entry["content"] if content is None else self._content(content)
        if append is not None and str(append).strip():
            content = self._content((content + "\n" + str(append).strip()) if content else append)
        tags = entry["tags"] if tags is None else self._line(tags if not isinstance(tags, (list, tuple)) else ", ".join(map(str, tags)), MAX_TAGS, "tags")
        if entry["kind"] != "list" and not content and not title:
            raise NoteError("the note is empty" if entry["kind"] == "note" else "the bookmark is empty")
        self._db.update_note(user_id, note_id, title, content, tags)
        return self.get(user_id, note_id)

    def delete(self, user_id: int, note_id: int) -> dict:
        entry = self.get(user_id, note_id)
        self._db.delete_note(user_id, note_id)
        return entry

    # ------------------------------------------------------------ list items

    def _list(self, user_id: int, note_id: int) -> dict:
        entry = self.get(user_id, note_id)
        if entry["kind"] != "list":
            raise NoteError(f"#{note_id} is a {entry['kind']}, not a list")
        return entry

    def _add_items(self, note_id: int, texts: list[str]) -> None:
        for text in texts:
            self._db.add_note_item(note_id, text)

    def add_items(self, user_id: int, note_id: int, items) -> dict:
        entry = self._list(user_id, note_id)
        texts = self._items(items)
        if not texts:
            raise NoteError("no item to add")
        if len(entry["items"]) + len(texts) > MAX_ITEMS:
            raise NoteError(f"a list holds at most {MAX_ITEMS} items")
        self._add_items(note_id, texts)
        self._db.touch_note(note_id)
        return self.get(user_id, note_id)

    def add_unique_items(self, user_id: int, note_id: int, items) -> dict:
        """adds only items not already on the list (case-insensitive), keeping existing ticks intact"""
        entry = self._list(user_id, note_id)
        existing = {item["text"].lower() for item in entry["items"]}
        new_texts = []
        for text in self._items(items):
            key = text.lower()
            if key not in existing:
                existing.add(key)
                new_texts.append(text)
        if not new_texts:
            return entry
        if len(entry["items"]) + len(new_texts) > MAX_ITEMS:
            raise NoteError(f"a list holds at most {MAX_ITEMS} items")
        self._add_items(note_id, new_texts)
        self._db.touch_note(note_id)
        return self.get(user_id, note_id)

    def find_item(self, entry: dict, item=None, item_id=None) -> dict:
        """the item of a list by its id, else by its text (exact, else the only one that contains it)"""
        items = entry["items"]
        if item_id not in (None, ""):
            try:
                item_id = int(str(item_id).strip().lstrip("#"))
            except ValueError:
                raise NoteNotFound(f"'{item_id}' is no item number")
            for found in items:
                if found["id"] == item_id:
                    return found
            raise NoteNotFound(f"the list has no item #{item_id}")
        text = " ".join(str(item or "").split()).lower()
        if not text:
            raise NoteError("which item?")
        exact = [found for found in items if found["text"].lower() == text]
        partial = exact or [found for found in items if text in found["text"].lower()]
        if not partial:
            raise NoteNotFound(f"'{item}' is not on the list")
        if len(partial) > 1:
            raise NoteError(f"'{item}' matches several items: " + ", ".join(found["text"] for found in partial))
        return partial[0]

    def set_checked(self, user_id: int, note_id: int, checked, item=None, item_id=None) -> dict:
        entry = self._list(user_id, note_id)
        found = self.find_item(entry, item, item_id)
        self._db.update_note_item(found["id"], checked=int(_flag(checked)))
        self._db.touch_note(note_id)
        return self.get(user_id, note_id)

    def edit_item(self, user_id: int, note_id: int, item_id: int, text=None, checked=None) -> dict:
        """changes an item's text or tick (the app's item edits)"""
        entry = self._list(user_id, note_id)
        found = self.find_item(entry, item_id=item_id)
        if text is not None:
            text = self._line(text, MAX_ITEM, "item")
            if not text:
                raise NoteError("the item is empty")
            self._db.update_note_item(found["id"], text=text)
        if checked is not None:
            self._db.update_note_item(found["id"], checked=int(_flag(checked)))
        self._db.touch_note(note_id)
        return self.get(user_id, note_id)

    def remove_item(self, user_id: int, note_id: int, item=None, item_id=None) -> dict:
        entry = self._list(user_id, note_id)
        found = self.find_item(entry, item, item_id)
        self._db.delete_note_item(found["id"])
        self._db.touch_note(note_id)
        return self.get(user_id, note_id)

    # ------------------------------------------------------------ how an entry looks

    @staticmethod
    def describe(entry: dict, with_contact: bool = False) -> str:
        """an entry for the model: its number, kind, title and text, a list with its items ticked or not"""
        contact = f" ({entry['contact_name']})" if with_contact and entry.get("contact_name") else ""
        head = f"#{entry['id']}{contact} {entry['kind']}" + (f" \"{entry['title']}\"" if entry["title"] else "")
        if entry["kind"] == "list":
            lines = [f"  [{'x' if item['checked'] else ' '}] {item['text']}" for item in entry["items"]]
            return head + ("\n" + "\n".join(lines) if lines else " (empty)")
        tags = f" [tags: {entry['tags']}]" if entry["tags"] else ""
        return head + tags + (f": {entry['content']}" if entry["content"] else "")
