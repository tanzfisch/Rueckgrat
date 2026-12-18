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
    assert cameras._alarms is not None and any(item.content == "Alarms" for item in cameras._menu.items)
    cameras._alarms_clicked(None)
    assert isinstance(shown[-1], CameraCategoriesDialog)


def test_a_camera_alert_notifies_and_other_messages_do_not(monkeypatch):
    shown = []
    monkeypatch.setattr(Notifier, "notify", classmethod(lambda cls, title, body, always=False: shown.append((title, body, always))))
    SurveillanceApp._incomming_message({"chat": {"role": "assistant", "content": "hi"}})
    SurveillanceApp._incomming_message({"camera_alert": {"camera": "Shed", "category": "critical", "message": "smoke detected"}})
    assert shown == [("Critical: Shed", "smoke detected", True)]


def test_windows_shows_a_toast_with_powershell_title_and_body_as_environment_not_script(monkeypatch):
    """#287 on Windows the alarm is a toast from Windows PowerShell, a failing call is only logged"""
    import types
    import flet as ft
    from rueckgrat_client.utils import notifier
    calls = []

    def run(args, **kw):
        calls.append((args, kw["env"]))
        return types.SimpleNamespace(returncode=1, stderr="no toast")

    monkeypatch.setattr(notifier.shutil, "which", lambda name: "C:/ps/powershell.exe" if name == "powershell" else None)
    monkeypatch.setattr(notifier.subprocess, "run", run)
    monkeypatch.setattr(notifier.threading, "Thread", lambda target, args, daemon: types.SimpleNamespace(start=lambda: target(*args)))
    monkeypatch.setattr(Notifier, "_page", types.SimpleNamespace(platform=ft.PagePlatform.WINDOWS))
    monkeypatch.setattr(Notifier, "_android", None)
    monkeypatch.setattr(Notifier, "_active", True)
    Notifier.camera_alert({"camera": "Shed", "category": "critical", "message": "smoke 'detected'"})
    args, env = calls[0]
    assert args[0] == "C:/ps/powershell.exe" and "smoke" not in " ".join(args)
    assert env["RG_NOTIFY_TITLE"] == "Critical: Shed" and env["RG_NOTIFY_BODY"] == "smoke 'detected'"
    Notifier.notify("Reply ready", "hi")                # not an alarm, the app is in front: nothing
    assert len(calls) == 1

def test_linux_gives_gdbus_no_argument_it_could_take_for_an_option(monkeypatch):
    """#299 a bare -1 (the expire timeout) made gdbus print its usage instead of notifying"""
    import types
    from rueckgrat_client.utils import notifier
    calls = []
    monkeypatch.setattr(notifier.shutil, "which", lambda name: "/usr/bin/gdbus")
    monkeypatch.setattr(notifier.subprocess, "run", lambda args, **kw: calls.append(args) or types.SimpleNamespace(returncode=0, stderr=""))
    Notifier._show_linux("Critical: Shed", "-1 smoke")
    method = calls[0].index("--method")
    assert not any(a.startswith("-") for a in calls[0][method + 2:]) and calls[0][-1] == "int32 -1"
