import shutil
import subprocess
import threading
from typing import Callable

import flet as ft

from rueckgrat_client.common import get_logger
logger = get_logger()

try:  # only bundled into the Android build (see pyproject.toml), absent on desktop
    from flet_notifications import Notifications
except ImportError:
    Notifications = None

APP_NAME = "Rückgrat"
BODY_LENGTH = 120


class Notifier:
    """
    System notifications for "reply finished" and "image ready", only while the app is not in front, and #287 the
    surveillance alarms (camera_alert, always). shared by chat and the surveillance app.

    Android: the local extension flet_notifications. Linux: org.freedesktop.Notifications over D-Bus
    with gdbus (part of glib, no python dependency). Other platforms: logged only.
    """
    _page = None
    _android = None    # Notifications service
    _active = True     # app in front with input focus, driven by on_app_lifecycle_state_change
    _lifecycle_handlers: list[Callable[[ft.AppLifecycleState], None]] = []

    @classmethod
    def attach(cls, page: ft.Page):
        cls._page = page
        page.on_app_lifecycle_state_change = cls._on_lifecycle
        if Notifications is not None and page.platform == ft.PagePlatform.ANDROID:
            cls._android = Notifications()
            page.services.append(cls._android)
            page.update()
            page.run_task(cls._request_permission)

    @classmethod
    def register_lifecycle(cls, callback: Callable[[ft.AppLifecycleState], None]):
        """the page has one on_app_lifecycle_state_change: Notifier owns it and passes the state on"""
        cls._lifecycle_handlers.append(callback)

    @classmethod
    def _on_lifecycle(cls, e: ft.AppLifecycleStateChangeEvent):
        cls._active = e.state == ft.AppLifecycleState.RESUME
        for cb in list(cls._lifecycle_handlers):
            try:
                cb(e.state)
            except Exception as ex:
                logger.error(f"lifecycle handler {cb!r} failed: {ex!r}")

    @classmethod
    async def _request_permission(cls):
        try:
            await cls._android.request_permission()
        except Exception as e:
            logger.warning("notification permission request failed: %r", e)

    @classmethod
    def notify(cls, title: str, body: str, always: bool = False):
        """ thread safe, never raises. does nothing while the user looks at the app, unless always (an alarm) """
        if (cls._active and not always) or cls._page is None:
            return
        body = " ".join(body.split())
        if len(body) > BODY_LENGTH:
            body = body[:BODY_LENGTH - 1] + "…"
        if cls._android is not None:
            cls._page.run_task(cls._show_android, title, body)
        elif cls._page.platform == ft.PagePlatform.LINUX:
            threading.Thread(target=cls._show_linux, args=(title, body), daemon=True).start()
        else:
            logger.debug(f"no notifications on {cls._page.platform}: {title}")

    @classmethod
    def camera_alert(cls, alert: dict):
        """#287 the notify alarm of a surveillance event (the hub's camera_alert message), even while the app is in front"""
        category = str(alert.get("category", "")).replace("_", " ")
        cls.notify(f"{category.capitalize()}: {alert.get('camera', 'camera')}", alert.get("message", ""), always=True)

    @classmethod
    async def _show_android(cls, title: str, body: str):
        try:
            if not await cls._android.show(title, body):
                logger.info("notification not shown, permission missing")
        except Exception as e:
            logger.warning("notification failed: %r", e)

    @staticmethod
    def _gvariant_string(text: str) -> str:
        return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"

    @classmethod
    def _show_linux(cls, title: str, body: str):
        gdbus = shutil.which("gdbus")
        if gdbus is None:
            logger.info("no notification: gdbus not found")
            return
        # Notify(app_name, replaces_id, app_icon, summary, body, actions, hints, expire_timeout)
        args = [gdbus, "call", "--session",
                "--dest", "org.freedesktop.Notifications",
                "--object-path", "/org/freedesktop/Notifications",
                "--method", "org.freedesktop.Notifications.Notify",
                cls._gvariant_string(APP_NAME), "0", "''",
                cls._gvariant_string(title), cls._gvariant_string(body), "[]", "{}", "-1"]
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=5)
            if result.returncode != 0:
                logger.info(f"no notification: {result.stderr.strip()}")
        except Exception as e:
            logger.info(f"no notification: {e!r}")
