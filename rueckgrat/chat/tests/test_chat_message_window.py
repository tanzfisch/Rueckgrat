"""#317 a long chat opens faster: opening a conversation shows only its newest MESSAGE_WINDOW messages (30, was 100).
no window: the controls are never on a page"""
import flet as ft
import pytest

from app.utils import Hub, Backroom, Capabilities, ConversationStatus
from app.ui.chat_page import ChatPage
from app.ui.widgets import ChatBubble


@pytest.fixture(autouse=True)
def no_drawing(monkeypatch):
    monkeypatch.setattr(ft.BaseControl, "update", lambda self: None)
    monkeypatch.setattr(Backroom, "_jobs", {})
    monkeypatch.setattr(Backroom, "_received", {})
    monkeypatch.setattr(Backroom, "_listeners", [])
    monkeypatch.setattr(ConversationStatus, "_last", {})


def stored(count: int) -> list[dict]:
    """a conversation of count messages, oldest first, as the hub stores them"""
    return [{"id": i, "role": "user" if i % 2 else "assistant", "content": f"message {i}", "attachments": []}
            for i in range(1, count + 1)]


@pytest.fixture
def hub(monkeypatch):
    """the hub answers like GET /conversations/{id}/messages: the last max_messages, oldest first"""
    asked = []

    def get_messages(cls, conversation_id, max_messages=100):
        asked.append(max_messages)
        return stored(250)[-max_messages:]

    monkeypatch.setattr(Hub, "get_messages", classmethod(get_messages))
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_contact", classmethod(lambda cls, contact_id: {"id": contact_id, "name": "Ada"}))
    monkeypatch.setattr(Hub, "get_user_data", classmethod(lambda cls: {}))
    monkeypatch.setattr(Hub, "get_conversations", classmethod(lambda cls, contact_id: []))
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    for name in ("contact_opened", "get_jobs", "register_incomming_message", "unregister_incomming_message",
                 "register_connection_state", "unregister_connection_state", "contact_closed"):
        monkeypatch.setattr(Hub, name, classmethod(lambda cls, *a: None))
    monkeypatch.setattr(Capabilities, "listen", classmethod(lambda cls, *a: None))
    monkeypatch.setattr(Capabilities, "unlisten", classmethod(lambda cls, *a: None))
    return asked


def open_chat() -> ChatPage:
    page = ChatPage(lambda *a, **k: None)
    page.files_dock.attach = page.side_menu.attach = lambda: None
    page.side_menu.set_build = lambda build: None
    page.header.set_contact = lambda contact: None
    page.on_enter(contact_id=1, conversation_id=11)
    return page


def test_opening_a_long_conversation_asks_for_the_newest_window(hub):
    assert ChatPage.MESSAGE_WINDOW == 30
    open_chat()
    assert hub == [30]


def test_opening_a_long_conversation_shows_only_the_newest_messages(hub):
    chat = open_chat()
    ids = sorted(chat._bubbles)
    assert len(ids) == 30
    assert ids == list(range(221, 251))                 # the newest 30 of 250
    rows = [row for row in chat.history.controls if isinstance(getattr(row, "data", None), ChatBubble)]
    assert [row.data for row in rows] == [chat._bubbles[i] for i in ids]   # oldest at the top, newest at the bottom
    assert chat.history.controls[-1] is chat.status_row


def test_a_short_conversation_shows_all_its_messages(hub, monkeypatch):
    monkeypatch.setattr(Hub, "get_messages", classmethod(lambda cls, conversation_id, max_messages=100: stored(12)[-max_messages:]))
    chat = open_chat()
    assert sorted(chat._bubbles) == list(range(1, 13))
