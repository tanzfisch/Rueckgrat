"""errors of the surveillance views as a message box (AppDialog.show_error: Close, or a click beside it), not as text in
the top bar or a dialog. transient progress (connecting to the camera ..., scanning ...) stays in the top bar.
no window, the hub is a stand-in"""
import asyncio

from rueckgrat_client.ui.app_dialog import AppDialog
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline
from rueckgrat_client.ui.talk_button import TalkButton
from app.utils import Hub
from tests.test_camera_timeline import NOW, managed, page  # noqa: F401  (the page fixture)


def boxes(page):
    return [d for d in page.dialogs if isinstance(d, AppDialog) and d.title is not None and d.title.value == "Error"]


def test_the_message_box_is_an_app_dialog_closed_by_close_or_a_click_beside_it(page):
    cameras = managed(page)
    box = AppDialog.show_error(cameras, "something failed")
    assert isinstance(box, AppDialog) and box.modal is False and box.open
    assert box.content.value == "something failed" and [a.content for a in box.actions] == ["Close"]
    box.actions[0].on_click(None)
    assert not box.open


def test_the_hub_not_answering_the_cameras_shows_a_message_box(page, monkeypatch):
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (None, False)))
    cameras = managed(page)
    asyncio.run(cameras.reload())
    assert cameras._info.value == "" and boxes(page)[-1].content.value == "the hub did not answer"


def test_a_camera_relay_that_is_not_available_shows_a_message_box(page, monkeypatch):
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: ([], False)))
    cameras = managed(page)
    asyncio.run(cameras.reload())
    assert boxes(page)[-1].content.value == "the camera relay is not available on the hub"   # the bar may say "no cameras yet"


def test_a_failed_scan_shows_a_message_box_and_scanning_stays_progress(page, monkeypatch):
    seen = []
    cameras = managed(page)

    def scan(cls):
        seen.append(cameras._info.value)
        return None
    monkeypatch.setattr(Hub, "scan_cameras", classmethod(scan))
    asyncio.run(cameras._scan_clicked(None))
    assert seen == ["scanning the network ..."]
    assert cameras._info.value == "" and boxes(page)[-1].content.value == "the scan failed" and not cameras._scan.disabled


def test_a_camera_the_hub_refused_to_save_or_delete_shows_a_message_box(page, monkeypatch):
    monkeypatch.setattr(Hub, "delete_camera", classmethod(lambda cls, camera_id: False))
    monkeypatch.setattr(Hub, "update_camera", classmethod(lambda cls, camera_id, **changes: None))
    cameras = managed(page)
    cameras._edit({"id": 1, "name": "Master"})
    asyncio.run(page.dialogs[-1]._on_delete())
    assert cameras._info.value == "" and boxes(page)[-1].content.value == "delete failed"
    asyncio.run(cameras._changed(lambda: None, "saved"))
    assert cameras._info.value == "" and boxes(page)[-1].content.value == "the hub refused it"


def test_the_timelines_hub_not_answering_shows_a_message_box(page):
    errors = []
    line = CameraTimeline(lambda since, until: None, lambda active: None, now=lambda: NOW, on_error=errors.append)
    assert not asyncio.run(line.load()) and errors == ["the hub did not answer"] and line._info.value == ""
    cameras = managed(page)
    cameras.show_timeline()
    assert cameras.timeline()._on_error == cameras._show_error


def test_the_people_dialogs_errors_show_a_message_box(page, monkeypatch):
    monkeypatch.setattr(CameraPeopleDialog, "page", property(lambda self: page), raising=False)

    class FakeHub:
        def get_camera_face_groups(self):
            return None

        def get_camera_faces(self):
            return None

        def create_camera_face_group(self, *args):
            return None
    dialog = CameraPeopleDialog(FakeHub())
    asyncio.run(dialog.load())
    assert len(boxes(page)) == 1 and boxes(page)[-1].content.value == "the hub did not answer" and boxes(page)[-1].modal is False
    dialog._new_group.controls[0].value = "family"
    asyncio.run(dialog._add_clicked(None))
    assert boxes(page)[-1].content.value == "the hub refused it (a name taken?)"


class FakeTile:
    def __init__(self):
        self.muted = True

    def is_muted(self):
        return self.muted

    def set_muted(self, muted):
        self.muted = muted


def talk(monkeypatch, page):
    info, errors, stopped = [], [], []

    class FakeStreamer:
        def __init__(self, **kwargs):
            self.on_message = kwargs["on_message"]

        def attach(self, page):
            pass

        async def start(self):
            pass

        async def stop(self):
            stopped.append(1)

        async def finish(self, timeout):
            stopped.append(1)
    monkeypatch.setattr("rueckgrat_client.ui.talk_button.AudioStreamer", FakeStreamer)
    monkeypatch.setattr(TalkButton, "page", property(lambda self: page), raising=False)
    monkeypatch.setattr(TalkButton, "update", lambda self: None)
    monkeypatch.setattr(Hub, "camera_talk_uri", classmethod(lambda cls, camera_id: "wss://hub.invalid/talk"), raising=False)
    return TalkButton(1, FakeTile(), info.append, on_error=errors.append), info, errors, stopped


def test_talking_that_the_hub_refuses_shows_a_message_box(page, monkeypatch):
    button, info, errors, stopped = talk(monkeypatch, page)
    asyncio.run(button.start())
    assert info[-1] == "connecting to the camera ..." and errors == []
    asyncio.run(button._on_message({"type": "error", "text": "this camera takes no audio"}))
    assert info[-1] == "" and errors == ["this camera takes no audio"] and not button.is_talking() and stopped


def test_a_camera_that_does_not_answer_the_talk_shows_a_message_box(page, monkeypatch):
    button, info, errors, stopped = talk(monkeypatch, page)
    monkeypatch.setattr(TalkButton, "CONNECT_SECONDS", 0.01)
    asyncio.run(button.start())
    asyncio.run(button._connect_timeout(button._streamer))
    assert info[-1] == "" and errors == ["the camera did not answer"] and not button.is_talking() and stopped


def test_a_camera_that_answers_the_talk_in_time_keeps_talking(page, monkeypatch):
    button, info, errors, stopped = talk(monkeypatch, page)
    monkeypatch.setattr(TalkButton, "CONNECT_SECONDS", 0.01)
    asyncio.run(button.start())
    streamer = button._streamer
    asyncio.run(button._on_message({"type": "talk.ready"}))
    asyncio.run(button._connect_timeout(streamer))
    assert info[-1] == "talking" and errors == [] and button.is_talking()


def test_a_custom_range_with_from_after_to_shows_a_message_box_and_keeps_the_range_dialog(page, monkeypatch):
    monkeypatch.setattr(CameraTimeline, "page", property(lambda self: page), raising=False)
    cameras = managed(page)
    cameras.show_timeline()
    page.run()
    line = cameras.timeline()
    before = line.time_range()
    line.open_range_dialog()
    dialog = page.dialogs[-1]
    line._start_field.value, line._end_field.value = line._end_field.value, line._start_field.value   # From after To
    asyncio.run(dialog.actions[1].on_click(None))                           # Apply
    box = boxes(page)[-1]
    assert box.open and box.content.value == "From must be before To"
    assert dialog.open and line.range_dialog_open() and line.time_range() == before
    assert line._start_field.error_text is None and line._end_field.error_text is None
    box.actions[0].on_click(None)                                           # Close: the range dialog is still there
    assert not box.open and dialog.open and line.range_dialog_open()
    line._start_field.value, line._end_field.value = line._end_field.value, line._start_field.value
    shown = tuple(line.parse_time(f.value) for f in (line._start_field, line._end_field))
    asyncio.run(dialog.actions[1].on_click(None))                           # a valid range applies and closes it
    assert not dialog.open and not line.range_dialog_open() and line.time_range() == shown
    assert len(boxes(page)) == 1
