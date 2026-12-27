"""#289 the Notes page of the Chat app: built headless, lists the hub's entries, filters, and saves edits itself."""
import flet as ft

from app.ui.notes_page import NotesPage
from app.ui.widgets.header import Header
from app.utils import Hub


class Navigator:
    def __init__(self):
        self.opened = []

    def __call__(self, page_name, **kwargs):
        self.opened.append((page_name, kwargs))

    def back(self):
        pass


ENTRIES = [
    {"id": 1, "contact_id": 1, "contact_name": "Ricard", "kind": "list", "title": "shopping", "content": "", "tags": "",
     "source": "", "items": [{"id": 5, "text": "tomatoes", "checked": False}, {"id": 6, "text": "ham", "checked": True}]},
    {"id": 2, "contact_id": 1, "contact_name": "Ricard", "kind": "note", "title": "Bank", "content": "get cash",
     "tags": "money", "source": "", "items": []},
    {"id": 3, "contact_id": 2, "contact_name": "Other", "kind": "bookmark", "title": "", "content": "simmer the rice",
     "tags": "", "source": "said by you", "items": []},
]


def setup(monkeypatch, calls):
    monkeypatch.setattr(Hub, "get_contacts", classmethod(lambda cls: [{"id": 1, "name": "Ricard"}, {"id": 2, "name": "Other"}]))

    def get_notes(cls, contact_id=None, kind=None, q=None):
        calls.append(("get", contact_id, kind, q))
        return [e for e in ENTRIES if (contact_id is None or e["contact_id"] == contact_id) and (kind is None or e["kind"] == kind)], None
    monkeypatch.setattr(Hub, "get_notes", classmethod(get_notes))
    monkeypatch.setattr(Hub, "edit_note", classmethod(lambda cls, note_id, **changes: calls.append(("edit", note_id, changes)) or ({}, None)))
    monkeypatch.setattr(Hub, "edit_note_item", classmethod(
        lambda cls, note_id, item_id, text=None, checked=None: calls.append(("item", note_id, item_id, text, checked)) or ({}, None)))


def texts(control):
    found = []
    stack = [control]
    while stack:
        c = stack.pop()
        if isinstance(c, ft.Text) and c.value:
            found.append(c.value)
        if isinstance(c, ft.TextField) and c.value:
            found.append(c.value)
        for attr in ("controls",):
            stack.extend(getattr(c, attr, None) or [])
        content = getattr(c, "content", None)
        if isinstance(content, ft.Control):
            stack.append(content)
    return found


def test_notes_is_offered_in_the_tools():
    assert "notes" in [route for route, _, _ in Header.offered_tools()]


def test_the_page_lists_notes_lists_and_bookmarks(monkeypatch):
    calls = []
    setup(monkeypatch, calls)
    page = NotesPage(Navigator())
    page._load_contacts()
    page.load()
    shown = texts(page._list_view)
    for expected in ("shopping", "tomatoes", "ham", "Bank", "get cash", "simmer the rice", "said by you"):
        assert expected in shown, expected
    assert len(page._list_view.controls) == 3
    page._kind = "list"
    page.load()
    assert calls[-1] == ("get", None, "list", None) and len(page._list_view.controls) == 1


def test_edits_save_themselves_without_a_save_button(monkeypatch):
    calls = []
    setup(monkeypatch, calls)
    page = NotesPage(Navigator())
    entry = ENTRIES[1]
    page._pending[(entry["id"], None, "content")] = (entry, "get cash and stamps")
    page._pending[(entry["id"], None, "title")] = (entry, "Bank run")
    page._pending[(1, 5, "text")] = (ENTRIES[0], "cherry tomatoes")
    page.flush()
    assert ("edit", 2, {"content": "get cash and stamps", "title": "Bank run"}) in calls
    assert ("item", 1, 5, "cherry tomatoes", None) in calls
    assert page._pending == {}
    page._load_contacts()
    page.load()
    assert not any(isinstance(c, ft.Text) and (c.value or "").lower() == "save" for c in page._list_view.controls)
