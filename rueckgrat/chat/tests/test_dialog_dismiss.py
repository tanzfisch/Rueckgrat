"""Martin: every dialog closes by its buttons or by a click beside it, like the People dialog (modal=False). no window"""
import inspect

import app.ui.backroom_page as backroom_page
import app.ui.conversations_page as conversations_page
import app.ui.transcribe_page as transcribe_page
import rueckgrat_client.ui.cameras_page as cameras_page
import app.ui.widgets.emoji_picker as emoji_picker
import app.ui.widgets.protocol_view as protocol_view
from rueckgrat_client.ui.app_dialog import AppDialog
from rueckgrat_client.ui.camera_dialog import CameraDialog
from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog
from rueckgrat_client.ui.camera_people_dialog import CameraPeopleDialog
from rueckgrat_client.ui.camera_timeline import CameraTimeline
from rueckgrat_client.ui.camera_zone_dialog import CameraZoneDialog
from app.ui.widgets.message_box import MessageBox


async def nothing(*a):
    pass


def test_the_app_dialogs_and_the_camera_dialogs_close_by_a_click_beside_them():
    camera = {"id": 1, "name": "Master", "label": "", "settings": {}}
    for dialog in (AppDialog(), CameraPeopleDialog(object()), CameraPeopleDialog(object(), read_only=True),
                   CameraDialog(camera, nothing), CameraZoneDialog(nothing),
                   CameraEventDialog("Door", {"id": 1, "message": "person", "started_at": 0.0, "ended_at": 1.0})):
        assert dialog.modal is False, type(dialog).__name__
    assert AppDialog(modal=True).modal is True          # a caller can still ask for a modal one


def test_the_message_box_closes_by_a_click_beside_it_and_answers_no():
    answers = []
    for kind in ("info", "question"):
        box = MessageBox._build(None, "sure?", None, kind, answers.append)
        assert box.modal is False
        box.on_dismiss(None)
    assert answers == [False, False]


def test_no_dialog_of_the_chat_app_is_modal_any_more():
    for module in (backroom_page, conversations_page, transcribe_page, cameras_page, emoji_picker, protocol_view,
                   CameraTimeline):
        source = inspect.getsource(module)
        assert "AlertDialog(" in source and "modal=True" not in source, module.__name__
    assert "Custom date range" in inspect.getsource(CameraTimeline)
