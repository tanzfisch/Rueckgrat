"""#244 the status widget of a conversation: the progress rows of agent jobs only in the conversation that owns the job,
also after a switch, a conversation that is opened asks the hub for the current progress at once, and its last status
message still going shows again. no window: the controls are never on a page"""
import flet as ft
import pytest

from app.utils import Hub, Backroom, Capabilities, ConversationStatus
from app.ui.widgets.status_widget import StatusWidget
from app.ui.chat_page import ChatPage


def job(job_id, conversation_id, percent=0, state="running", kind="job"):
    return {"job_id": job_id, "kind": kind, "name": job_id, "state": state, "conversation_id": conversation_id, "percent": percent}


@pytest.fixture(autouse=True)
def no_drawing(monkeypatch):
    monkeypatch.setattr(ft.BaseControl, "update", lambda self: None)
    monkeypatch.setattr(Backroom, "_jobs", {})
    monkeypatch.setattr(Backroom, "_received", {})
    monkeypatch.setattr(Backroom, "_listeners", [])
    monkeypatch.setattr(ConversationStatus, "_last", {})


def rows(widget: StatusWidget) -> dict:
    return {job_id: row.controls[1].value for job_id, row in widget.job_rows.items()}


def test_job_update_shows_only_in_its_conversation():
    widget = StatusWidget()
    widget.set_conversation(11)
    widget.on_job_update(job("audiobook", 11, 40))
    widget.on_job_update(job("fractal", 12, 70))       # another conversation of the same contact
    widget.on_job_update(job("other", 21, 10))         # another contact's
    widget.on_job_update(job("no-conversation", None, 10))
    assert rows(widget) == {"audiobook": 0.4}
    assert widget.jobs.visible and widget.visible


def test_snapshot_of_several_jobs_keeps_only_the_open_conversations():
    widget = StatusWidget()
    widget.set_conversation(12)
    widget.on_jobs([job("audiobook", 11, 40), job("fractal", 12, 70), job("render", 12, 5), job("old", 12, state="done"),
                    job("pass", 12, kind="task")])
    assert rows(widget) == {"fractal": 0.7, "render": 0.05}


def test_switching_conversation_drops_the_old_rows():
    widget = StatusWidget()
    widget.set_conversation(11)
    widget.on_job_update(job("audiobook", 11, 40))
    widget.set_conversation(12)
    assert rows(widget) == {} and not widget.visible
    widget.on_job_update(job("audiobook", 11, 50))     # still running, still not this conversation's
    widget.on_job_update(job("fractal", 12, 70))
    assert rows(widget) == {"fractal": 0.7} and widget.conversation_id() == 12


def test_no_conversation_shows_no_job():
    widget = StatusWidget()
    widget.on_jobs([job("audiobook", 11, 40)])
    assert rows(widget) == {}


def test_a_finished_job_loses_its_row():
    widget = StatusWidget()
    widget.set_conversation(11)
    widget.on_job_update(job("audiobook", 11, 40))
    widget.on_job_update(job("audiobook", 11, 100, state="done"))
    assert rows(widget) == {} and not widget.visible


@pytest.fixture
def hub(monkeypatch):
    """the hub calls of opening a conversation: nothing stored, what was sent is recorded"""
    sent = []
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "get_contact", classmethod(lambda cls, contact_id: {"id": contact_id, "name": "Ada"}))
    monkeypatch.setattr(Hub, "get_user_data", classmethod(lambda cls: {}))
    monkeypatch.setattr(Hub, "get_messages", classmethod(lambda cls, conversation_id, max_messages=100: []))
    monkeypatch.setattr(Hub, "get_conversations", classmethod(lambda cls, contact_id: []))
    monkeypatch.setattr(Hub, "download_file", classmethod(lambda cls, *a, **k: None))
    monkeypatch.setattr(Hub, "contact_opened", classmethod(lambda cls, *a: sent.append(("contact_opened",) + a) or True))
    monkeypatch.setattr(Hub, "get_jobs", classmethod(lambda cls: sent.append(("get_jobs",)) or True))
    for name in ("register_incomming_message", "unregister_incomming_message", "register_connection_state",
                 "unregister_connection_state", "contact_closed"):
        monkeypatch.setattr(Hub, name, classmethod(lambda cls, *a: None))
    monkeypatch.setattr(Capabilities, "listen", classmethod(lambda cls, *a: None))
    monkeypatch.setattr(Capabilities, "unlisten", classmethod(lambda cls, *a: None))
    return sent


def open_chat(contact_id, conversation_id) -> ChatPage:
    page = ChatPage(lambda *a, **k: None)
    page.files_dock.attach = page.side_menu.attach = lambda: None
    page.files_dock.detach = page.side_menu.detach = lambda: None
    page.header.set_contact = lambda contact: None     # the header's look, not on a page here
    page.on_enter(contact_id=contact_id, conversation_id=conversation_id)
    return page


def test_joining_asks_the_hub_for_the_current_progress_and_shows_its_own(hub):
    Backroom.on_message({"jobs": {"items": [job("audiobook", 11, 40), job("fractal", 12, 70)]}})
    chat = open_chat(1, 11)
    assert ("get_jobs",) in hub                                # the snapshot at once, not the next job_update
    assert rows(chat.status_widget) == {"audiobook": 0.4}      # as last known until it comes
    chat.on_incomming_message({"jobs": {"items": [job("audiobook", 11, 65), job("fractal", 12, 80)]}})  # the hub's answer
    assert rows(chat.status_widget) == {"audiobook": 0.65}
    chat.on_incomming_message({"job_update": job("fractal", 12, 90)})
    assert rows(chat.status_widget) == {"audiobook": 0.65}


def test_rejoining_another_conversation_shows_only_its_jobs(hub):
    Backroom.on_message({"jobs": {"items": [job("audiobook", 11, 40), job("fractal", 12, 70)]}})
    open_chat(1, 11)
    second = open_chat(1, 12)      # the navigator makes a new page for the other conversation
    assert rows(second.status_widget) == {"fractal": 0.7}
    assert hub.count(("get_jobs",)) == 2


########### the last status message of a conversation
def status(conversation_id, message=None, state=None):
    status = {"conversation_id": conversation_id}
    if message is not None:
        status["message"] = message
    if state is not None:
        status["state"] = state
    return {"status": status}


def shown(widget: StatusWidget):
    """the text and the spinner the widget shows, None: no text"""
    return (widget.label.value if widget.label.visible else None), widget.gif.visible


def arrive(chat: ChatPage, message: dict):
    """a hub message as the app gets it: ConversationStatus (attached at start) and the open chat"""
    ConversationStatus.on_message(message)
    chat.on_incomming_message(message)


def test_the_last_status_of_each_conversation_is_kept_until_it_ends():
    for message in (status(11, "thinking"), status(11, "searching the web"), status(12, "thinking"), {"status": {"message": "no conversation"}}):
        ConversationStatus.on_message(message)
    assert ConversationStatus.last(11)["message"] == "searching the web"     # the newest, whatever step it is
    assert ConversationStatus.last(12)["message"] == "thinking"
    ConversationStatus.on_message(status(11, state="done"))
    ConversationStatus.on_message(status(12, state="reset"))
    assert ConversationStatus.last(11) is None and ConversationStatus.last(12) is None
    ConversationStatus.on_message(status(11, "thinking"))
    ConversationStatus.clear()          # another hub
    assert ConversationStatus.last(11) is None


def test_reopening_shows_the_last_status_and_follows_the_new_ones(hub):
    ConversationStatus.on_message(status(11, "thinking"))
    ConversationStatus.on_message(status(11, "searching the web"))
    ConversationStatus.on_message(status(12, "finalize answer"))
    chat = open_chat(1, 11)
    assert shown(chat.status_widget) == ("searching the web", True) and chat.status_widget.visible
    chat.on_incomming_message(status(12, "making pdf"))     # another conversation's: not here
    assert shown(chat.status_widget) == ("searching the web", True)
    arrive(chat, status(11, "finalize answer"))
    assert shown(chat.status_widget) == ("finalize answer", True)
    arrive(chat, status(11, state="done"))
    assert shown(chat.status_widget) == (None, False)
    assert shown(open_chat(1, 11).status_widget) == (None, False)        # ended: nothing old again


def test_switching_shows_only_the_open_conversations_status_and_bars(hub):
    Backroom.on_message({"jobs": {"items": [job("audiobook", 11, 40), job("fractal", 12, 70)]}})
    ConversationStatus.on_message(status(11, "finalize answer"))
    first = open_chat(1, 11)
    assert shown(first.status_widget) == ("finalize answer", True) and rows(first.status_widget) == {"audiobook": 0.4}
    second = open_chat(1, 12)      # the other conversation: no status of its own, only its job
    assert shown(second.status_widget) == (None, False) and rows(second.status_widget) == {"fractal": 0.7}
    back = open_chat(1, 11)
    assert shown(back.status_widget) == ("finalize answer", True) and rows(back.status_widget) == {"audiobook": 0.4}
