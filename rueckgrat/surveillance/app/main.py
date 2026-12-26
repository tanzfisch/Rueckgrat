import asyncio
import atexit
import time

import flet as ft

from rueckgrat_client.common import get_logger, set_log_level
from rueckgrat_client.common.i18n import set_language, t
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_trust import HubTrust
from rueckgrat_client.utils.client_update import ClientUpdate
from rueckgrat_client.utils.notifier import Notifier
from rueckgrat_client.utils.camera_alarm_controller import CameraAlarmController
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.app_dialog import AppDialog
from app.surveillance_config import SurveillanceConfig
from app.ui import HubAddressView, LoginView, CamerasPage, SettingsPage

logger = get_logger()

TOKEN_REFRESH_SECONDS = 45 * 60
NO_ACCESS = "This account has no access to the surveillance tool."


class SurveillanceApp:
    """#273 the surveillance app: the hub (asked once, unless the installer set it), its certificate (trust on first use),
    the login or the stored session, then the cameras, for users the hub lets use the surveillance tool (the others are
    logged out again). keeps the session fresh"""

    def __init__(self, page: ft.Page, config: SurveillanceConfig):
        self._page = page
        self._config = config
        page.title = t("auth.surveillance_title")
        page.padding = 0
        self._update = ClientUpdate.for_platform("surveillance", config, page)     # #285 the app updates itself from GitHub
        self._settings_open = False
        # #286 the network settings switched to another hub: its login, its certificate first
        Hub.register_hub_switch(lambda: page.run_task(self._hub_switched))
        page.run_task(self._start)

    async def _start(self):
        if not self._config.has_config():
            await self._ask_hub()
        if not await self._trusted():
            self._page.add(ft.Text(t("auth.cert_not_trusted")))
            return
        refreshed = await Hub.refresh_session() if Hub.has_stored_session() else False
        if refreshed is False:
            self._show(LoginView(self._login))
        elif refreshed is None:     # the hub could not be asked: the cameras page says so, the hub decides who may use it
            self._show(self._cameras())
        else:
            await self._open_cameras()
        await self._refresh_loop()

    @staticmethod
    def _incomming_message(msg: dict):
        """#287/#310 a message of the hub: camera_alert & camera_alarm_cleared go through CameraAlarmController"""
        if "camera_alert" in msg:
            CameraAlarmController.handle_alert(msg["camera_alert"])
        if "camera_alarm_cleared" in msg:
            CameraAlarmController.handle_cleared(msg["camera_alarm_cleared"])

    def _cameras(self) -> CamerasPage:
        """#286 the cameras with the settings button, the logout is in the settings' Account"""
        # #312 the priority cameras picked on this device, kept in its settings
        cameras = CamerasPage(on_settings=self._open_settings)
        if hasattr(cameras, "set_priority_cameras"):     # the tests put a stand-in here
            cameras.set_priority_cameras(getattr(self._config, "priority_cameras", []), self._save_priority_cameras)
        if hasattr(cameras, "set_software_video_rendering"):
            cameras.set_software_video_rendering(getattr(self._config, "software_video_rendering", False))
        return cameras

    def _save_priority_cameras(self, ids: list[int]):
        self._config.priority_cameras = ids

    def _open_settings(self, tab: str | None = None):
        self._settings_open = True
        self._show(SettingsPage(self._close_settings, self._logged_out_from_settings, self._mode_changed, tab))

    async def _close_settings(self):
        """back to the cameras. a forgotten certificate (#251) is asked again first, the hub may have been changed"""
        self._settings_open = False
        if Hub.hub_trust().pending() and not await self._trusted():
            self._show(ft.Text(t("auth.cert_not_trusted")))
            return
        if Hub.access_token or Hub.has_stored_session():
            self._show(self._cameras())
        else:     # the network settings switched to another hub
            self._show(LoginView(self._login))

    async def _logged_out_from_settings(self):
        self._settings_open = False
        await self._logout()

    def _mode_changed(self, tab: str = "Appearance"):
        # every view is built anew with the new colours, the settings open on the target tab again
        self._open_settings(tab)

    async def _hub_switched(self):
        """#251 the network settings switched to another hub: the session was the old hub's, the new hub's certificate
        is checked like at a start"""
        if not self._settings_open:
            self._show(LoginView(self._login))
        if not await self._trusted() and not self._settings_open:
            self._show(ft.Text(t("auth.cert_not_trusted")))

    async def _show_cameras(self) -> str | None:
        """the cameras for a user who may use the surveillance tool (Hub.surveillance_allowed): None. for the others: they are
        logged out and the message for the login is returned"""
        if Hub.surveillance_allowed:
            self._show(self._cameras())
            return None
        await Hub.logout()
        return NO_ACCESS

    async def _open_cameras(self):
        """_show_cameras for a session that goes on (stored, refreshed): the login says why when it must be left"""
        message = await self._show_cameras()
        if message:
            self._show(LoginView(self._login, message))

    async def _ask_hub(self):
        saved = asyncio.get_running_loop().create_future()

        async def save(host: str, port: str):
            self._config.host, self._config.port = host, port
            await Hub.switch_hub()      # the hub of the settings now
            saved.set_result(True)

        self._show(HubAddressView(self._config.host, self._config.port, save))
        await saved

    def _show(self, view):
        self._page.controls = [view]
        self._page.update()

    async def _trusted(self) -> bool:
        state = await asyncio.to_thread(Hub.check_trust)
        trust = Hub.hub_trust()
        if state == HubTrust.UNKNOWN:
            if await self._ask(f"First connection to the hub {trust.key()}. Check that this is your hub's certificate:\n\n"
                               f"SHA-256 {trust.fingerprint()}", "New hub certificate", "Trust"):
                return Hub.trust_certificate()
            Hub.decline_certificate()
            return False
        if state == HubTrust.CHANGED:
            if await self._ask(f"The hub {trust.key()} shows a different certificate than the one trusted before.\n\n"
                               f"trusted: SHA-256 {trust.pinned_fingerprint()}\nshown now: SHA-256 {trust.fingerprint()}\n\n"
                               f"Forget the old one only if the hub got a new certificate on purpose.",
                               "Hub certificate changed", "Forget the old one"):
                Hub.forget_certificate()
                return await self._trusted()
            return False
        if state == HubTrust.INVALID:
            await self._ask(f"The certificate of the hub {trust.key()} can not be used: {trust.error()}", "Hub certificate")
            return False
        return True

    async def _ask(self, message: str, title: str, ok_text: str = "") -> bool:
        """a dialog with Ok (and Cancel when ok_text is given), True for ok_text"""
        answer = asyncio.get_running_loop().create_future()

        def close(result):
            dialog.open = False
            self._page.update()
            if not answer.done():
                answer.set_result(result)

        actions = [ft.TextButton(ok_text, on_click=lambda e: close(True)), ft.TextButton(t("common.cancel"), on_click=lambda e: close(False))] \
            if ok_text else [ft.TextButton(t("common.ok"), on_click=lambda e: close(False))]
        dialog = AppDialog(fit_width=False, modal=False, on_dismiss=lambda e: close(False), title=ft.Text(title), content=ft.Text(message, selectable=True), actions=actions)
        self._page.show_dialog(dialog)
        return await answer

    async def _login(self, name: str, password: str) -> str | None:
        message = Hub.login_user(name, password)
        if message is None:
            message = await self._show_cameras()
        return message

    async def _logout(self):
        await Hub.logout()
        self._show(LoginView(self._login))

    async def _check_update(self):
        """#285 the hub's heartbeat brings its version: a newer build in its GitHub release is downloaded and installed
        beside the loop"""
        await asyncio.to_thread(Hub.check_health)
        self._page.run_task(self._update.check)

    async def _refresh_loop(self):
        while True:
            await asyncio.sleep(60)
            await self._check_update()
            if Hub.refresh_token and (not Hub.access_token or time.time() - Hub.token_time > TOKEN_REFRESH_SECONDS):   # none: the hub refused it (401)
                refreshed = await Hub.refresh_session()
                if refreshed is False:
                    self._show(LoginView(self._login))
                elif refreshed and not Hub.surveillance_allowed:     # taken away meanwhile
                    await self._open_cameras()


def main():
    config = SurveillanceConfig()
    set_log_level(config.log_level)
    set_language(config.ui_language)
    Hub.init(config, app="surveillance")
    atexit.register(Hub.shutdown)
    # #287 the alarms of the surveillance events: a notification (the Notifier shared with chat)
    Hub.register_incomming_message(SurveillanceApp._incomming_message)
    def flet_main(page: ft.Page):
        theme.apply_theme(page, config.theme, config.font_scale)     # #286 the appearance of the settings, like chat's
        Notifier.attach(page)
        CameraAlarmController.attach(page)
        SurveillanceApp(page, config)

    ft.run(flet_main)


if __name__ == "__main__":
    main()
