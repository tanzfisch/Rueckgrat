"""#289 notes, lists and bookmarks: the db and UserNotes, the notes tool's actions and the /notes routes
(TestClient without lifespan). no network, no model calls."""
import importlib.abc
import importlib.machinery
import sys

import pytest
from unittest import mock

from app.utils.db import ChatDB, SCHEMA_VERSION
from app.utils.user_notes import UserNotes, NoteError, NoteNotFound
from app.tools.notes_tool import NotesTool


STUBBED = ("torch", "silero_vad", "TTS", "faster_whisper", "sentence_transformers")


class Stub(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """the heavy modules app.main imports, which these tests never use, as mocks when they are not installed"""

    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in STUBBED:
            return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        module = mock.MagicMock()
        module.__path__, module.__spec__, module.__name__ = [], spec, spec.name
        return module

    def exec_module(self, module):
        pass


def make(tmp_path):
    db = ChatDB(str(tmp_path / "chat.db"))
    ann = db.create_user("ann", "x")
    bob = db.create_user("bob", "x")
    a1 = db.create_contact(ann, "Ricard")
    a2 = db.create_contact(ann, "Other")
    b1 = db.create_contact(bob, "Bob's")
    return db, ann, bob, a1, a2, b1


def run(db, user_id, contact_id, conversation_id, **call):
    tool = NotesTool(db, None, user_id, contact_id, conversation_id, {"tool": "notes", **call})
    tool.execute()
    return tool.get_result().get("notes", {})


def test_schema_has_the_notes_tables(tmp_path):
    db, *_ = make(tmp_path)
    with db.get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"notes", "note_items"} <= tables


def test_notes_lists_and_items(tmp_path):
    db, ann, bob, a1, a2, b1 = make(tmp_path)
    notes = UserNotes(db)
    note = notes.create(ann, a1, "note", "Bank", "go to the bank later")
    assert note["kind"] == "note" and note["contact_name"] == "Ricard"
    shopping = notes.create(ann, a1, "list", "shopping", items=["tomatoes", "capsicum"])
    shopping = notes.add_items(ann, shopping["id"], "ham, milk")
    assert [i["text"] for i in shopping["items"]] == ["tomatoes", "capsicum", "ham", "milk"]
    shopping = notes.set_checked(ann, shopping["id"], True, item="Tomatoes")
    assert shopping["items"][0]["checked"] is True
    shopping = notes.set_checked(ann, shopping["id"], False, item="tomato")
    assert shopping["items"][0]["checked"] is False
    shopping = notes.remove_item(ann, shopping["id"], item="milk")
    assert [i["text"] for i in shopping["items"]] == ["tomatoes", "capsicum", "ham"]
    item = shopping["items"][1]
    shopping = notes.edit_item(ann, shopping["id"], item["id"], text="red capsicum", checked=True)
    assert shopping["items"][1] == {"id": item["id"], "text": "red capsicum", "checked": True}
    note = notes.edit(ann, note["id"], append="before the bank run")
    assert note["content"] == "go to the bank later\nbefore the bank run"
    assert [e["id"] for e in notes.list(ann, query="capsicum")] == [shopping["id"]]
    assert [e["id"] for e in notes.list(ann, query="bank")] == [note["id"]]
    assert notes.list(ann, query="%") == []
    notes.create(ann, a2, "note", content="other contact")
    assert len(notes.list(ann)) == 3 and len(notes.list(ann, a1)) == 2
    # another user sees and changes nothing
    assert notes.list(bob) == []
    with pytest.raises(NoteNotFound):
        notes.get(bob, note["id"])
    with pytest.raises(NoteNotFound):
        notes.create(bob, a1, "note", content="mine now")
    with pytest.raises(NoteError):
        notes.create(ann, a1, "note", content="   ")
    with pytest.raises(NoteError):
        notes.add_items(ann, note["id"], ["x"])
    assert notes.delete(ann, note["id"])["id"] == note["id"]
    with pytest.raises(NoteNotFound):
        notes.get(ann, note["id"])
    # a deleted contact takes its entries and their items with it
    db.delete_contact(a1)
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM note_items").fetchone()[0] == 0


def test_tool_lists_notes_and_bookmarks(tmp_path):
    db, ann, bob, a1, a2, b1 = make(tmp_path)
    conv = db.create_conversation(ann, a1)
    db.add_message(conv, "user", "How do I cook rice?", "ann")
    db.add_message(conv, "assistant", "Rinse it, then simmer 1 cup of rice with 2 cups of water for 18 minutes.", "Ricard")
    db.add_message(conv, "user", "Please bookmark what you just said.", "ann")

    assert "saved" in run(db, ann, a1, conv, action="create", kind="list", title="shopping")["text"]
    result = run(db, ann, a1, conv, action="add", items=["tomatoes", "capsicum", "ham"])
    assert "tomatoes" in result["text"] and "ham" in result["text"]
    result = run(db, ann, a1, conv, action="check", item="capsicum")
    assert "[x] capsicum" in result["text"]
    result = run(db, ann, a1, conv, action="uncheck", item="capsicum")
    assert "[ ] capsicum" in result["text"]
    result = run(db, ann, a1, conv, action="remove", item="ham")
    assert "ham" not in result["text"]
    result = run(db, ann, a1, conv, action="read", kind="list")
    assert "shopping" in result["text"] and "tomatoes" in result["text"]

    result = run(db, ann, a1, conv, action="create", kind="note",
                 content="go to the bank later and get some cash out before the bank run happens")
    assert "bank run" in result["text"]
    result = run(db, ann, a1, conv, action="bookmark")
    assert "simmer 1 cup of rice" in result["text"] and "bookmark" in result["text"]
    result = run(db, ann, a1, conv, action="search", query="bank")
    assert "bank run" in result["text"] and "rice" not in result["text"]
    result = run(db, ann, a1, conv, action="read")
    assert result["text"].count("#") == 3

    notes = UserNotes(db)
    note = [e for e in notes.list(ann, a1) if e["kind"] == "note"][0]
    result = run(db, ann, a1, conv, action="append", id=note["id"], text="bring the card")
    assert "bring the card" in result["text"]
    result = run(db, ann, a1, conv, action="update", id=f"#{note['id']}", title="Bank")
    assert '"Bank"' in result["text"]
    result = run(db, ann, a1, conv, action="delete", id=note["id"])
    assert "deleted" in result["text"]
    assert len(notes.list(ann, a1)) == 2

    # another contact of the same user does not change this contact's entries by id
    other = notes.list(ann, a1)[0]
    assert "error" in run(db, ann, a2, conv, action="delete", id=other["id"])
    assert "error" in run(db, ann, a1, conv, action="dance")
    assert "error" in run(db, ann, a1, conv, action="check", item="unicorn")


def test_tool_prompt_lists_the_contacts_entries(tmp_path):
    db, ann, bob, a1, a2, b1 = make(tmp_path)
    NotesTool.notes = UserNotes(db)
    try:
        assert "none" in NotesTool.prompt_for(ann, a1, 1)
        NotesTool.notes.create(ann, a1, "list", "shopping", items=["tea"])
        prompt = NotesTool.prompt_for(ann, a1, 1, loop=False)
        assert 'list "shopping"' in prompt and "tea" not in prompt.split("Examples:")[0].split("YOUR NOTES")[1]
    finally:
        NotesTool.notes = None
    from app.tools.tool_registry import ToolRegistry
    assert "notes" in ToolRegistry.TOOL_RANK


def test_notes_routes(tmp_path):
    sys.meta_path.append(Stub())
    try:
        import app.main as hub
    except ImportError as e:
        pytest.skip(f"app.main does not import here: {e}")
    from fastapi.testclient import TestClient
    db, ann, bob, a1, a2, b1 = make(tmp_path)
    hub.app.state.db = db
    hub.app.state.notes = UserNotes(db)
    user = {"name": "ann"}
    hub.app.dependency_overrides[hub.get_current_user] = lambda: user["name"]
    client = TestClient(hub.app)
    try:
        created = client.post("/notes", json={"contact_id": a1, "kind": "list", "title": "todo", "items": ["call mum"]})
        assert created.status_code == 200, created.text
        todo = created.json()["note"]
        assert todo["items"][0]["text"] == "call mum"
        added = client.post(f"/notes/{todo['id']}/items", json={"text": "pay rent"}).json()["note"]
        rent = added["items"][1]
        ticked = client.patch(f"/notes/{todo['id']}/items/{rent['id']}", json={"checked": True}).json()["note"]
        assert ticked["items"][1]["checked"] is True
        renamed = client.patch(f"/notes/{todo['id']}/items/{rent['id']}", json={"text": "pay the rent"}).json()["note"]
        assert renamed["items"][1]["text"] == "pay the rent"
        left = client.delete(f"/notes/{todo['id']}/items/{rent['id']}").json()["note"]
        assert [i["text"] for i in left["items"]] == ["call mum"]

        note = client.post("/notes", json={"contact_id": a2, "kind": "note", "title": "Idea", "content": "build a shelf"}).json()["note"]
        edited = client.patch(f"/notes/{note['id']}", json={"content": "build two shelves"}).json()["note"]
        assert edited["content"] == "build two shelves" and edited["title"] == "Idea"
        assert client.post("/notes", json={"contact_id": a1, "kind": "note", "content": ""}).status_code == 400
        assert client.post("/notes", json={"contact_id": b1, "kind": "note", "content": "x"}).status_code == 404

        assert len(client.get("/notes").json()["notes"]) == 2
        assert [n["id"] for n in client.get("/notes", params={"contact_id": a2}).json()["notes"]] == [note["id"]]
        assert [n["id"] for n in client.get("/notes", params={"kind": "list"}).json()["notes"]] == [todo["id"]]
        assert [n["id"] for n in client.get("/notes", params={"q": "shelves"}).json()["notes"]] == [note["id"]]
        assert client.get("/notes", params={"kind": "poem"}).status_code == 400

        user["name"] = "bob"
        assert client.get("/notes").json()["notes"] == []
        assert client.patch(f"/notes/{note['id']}", json={"title": "yours"}).status_code == 404
        assert client.delete(f"/notes/{note['id']}").status_code == 404
        user["name"] = "ann"
        assert client.delete(f"/notes/{note['id']}").status_code == 200
        assert len(client.get("/notes").json()["notes"]) == 1
    finally:
        hub.app.dependency_overrides.clear()

def test_tool_create_reuses_existing_title_on_merged_turns(tmp_path):
    """Repeated create calls with the same title (e.g. merged rapid follow-ups) reuse the entry instead of duplicating."""
    db, ann, bob, a1, a2, b1 = make(tmp_path)
    conv = db.create_conversation(ann, a1)
    notes = UserNotes(db)

    res1 = run(db, ann, a1, conv, action='create', kind='list', title='Weekend Groceries', items=['milk', 'eggs', 'bread'])
    assert 'saved' in res1['text']
    run(db, ann, a1, conv, action='check', title='Weekend Groceries', item='milk')

    res2 = run(db, ann, a1, conv, action='create', kind='list', title='weekend groceries', items=['milk', 'eggs', 'bread', 'butter'])
    assert 'error' not in res2
    lists = notes.list(ann, a1, 'list')
    assert len(lists) == 1
    assert [(i['text'], i['checked']) for i in lists[0]['items']] == [
        ('milk', True), ('eggs', False), ('bread', False), ('butter', False)
    ]

    res3 = run(db, ann, a1, conv, action='add_item', title='Weekend Groceries', item='Tomaten')
    assert 'error' not in res3 and 'Tomaten' in res3['text']
    assert [i['text'] for i in notes.list(ann, a1, 'list')[0]['items']][-1] == 'Tomaten'

    run(db, ann, a1, conv, action='create', kind='note', title='Gartenplan', content='Beete vorbereiten')
    run(db, ann, a1, conv, action='create', kind='note', title='gartenplan', content='Beete vorbereiten')
    assert len(notes.list(ann, a1, 'note')) == 1
    assert notes.list(ann, a1, 'note')[0]['content'] == 'Beete vorbereiten'
    run(db, ann, a1, conv, action='create', kind='note', title='Gartenplan', content='Tomaten aussäen')
    assert len(notes.list(ann, a1, 'note')) == 1
    assert notes.list(ann, a1, 'note')[0]['content'] == 'Beete vorbereiten\nTomaten aussäen'
