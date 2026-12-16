"""#287 the surveillance app's alarms: Alarms (CameraCategoriesDialog of rueckgrat_client) and the camera_alert
notification with the Notifier shared with chat. no window"""
from app.ui import CamerasPage
from app.main import SurveillanceApp
from rueckgrat_client.ui.camera_categories_dialog import CameraCategoriesDialog
from rueckgrat_client.utils.notifier import Notifier


def test_the_surveillance_app_has_the_alarms_button(monkeypatch):
    shown = []
    cameras = CamerasPage(lambda: None)
    monkeypatch.setattr(CamerasPage, "page", property(lambda self: type("Page", (), {"show_dialog": lambda s, d: shown.append(d)})()),
                        raising=False)
    assert cameras._alarms is not None and cameras._alarms.content == "Alarms"
    cameras._alarms_clicked(None)
    assert isinstance(shown[-1], CameraCategoriesDialog)


def test_a_camera_alert_notifies_and_other_messages_do_not(monkeypatch):
    shown = []
    monkeypatch.setattr(Notifier, "notify", classmethod(lambda cls, title, body, always=False: shown.append((title, body, always))))
    SurveillanceApp._incomming_message({"chat": {"role": "assistant", "content": "hi"}})
    SurveillanceApp._incomming_message({"camera_alert": {"camera": "Shed", "category": "critical", "message": "smoke detected"}})
    assert shown == [("Critical: Shed", "smoke detected", True)]
