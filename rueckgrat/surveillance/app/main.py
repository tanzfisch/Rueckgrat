import asyncio
import atexit
import time

import flet as ft

from rueckgrat_client.common import get_logger, set_log_level
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_trust import HubTrust
from rueckgrat_client.utils.client_update import ClientUpdate
from app.surveillance_config import SurveillanceConfig
from app.ui import HubAddressView, LoginView, CamerasPage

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
        page.title = "Rückgrat surveillance"
        page.padding = 0
        self._update = ClientUpdate.for_platform("surveillance", config, page)     # #285 the app updates itself from GitHub
        page.run_task(self._start)

    async def _start(self):
        if not self._config.has_config():
            await self._ask_hub()
        if not await self._trusted():
            self._page.add(ft.Text("the hub's certificate is not trusted"))
            return
        refreshed = await Hub.refresh_session() if Hub.has_stored_session() else False
        if refreshed is False:
            self._show(LoginView(self._login))
        elif refreshed is None:     # the hub could not be asked: the cameras page says so, the hub decides who may use it
            self._show(CamerasPage(self._logout))
        else:
            await self._open_cameras()
        await self._refresh_loop()

    async def _show_cameras(self) -> str | None:
        """the cameras for a user who may use the surveillance tool (Hub.surveillance_allowed): None. for the others: they are
        logged out and the message for the login is returned"""
        if Hub.surveillance_allowed:
            self._show(CamerasPage(self._logout))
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

        actions = [ft.TextButton(ok_text, on_click=lambda e: close(True)), ft.TextButton("Cancel", on_click=lambda e: close(False))] \
            if ok_text else [ft.TextButton("Ok", on_click=lambda e: close(False))]
        dialog = ft.AlertDialog(modal=False, on_dismiss=lambda e: close(False), title=ft.Text(title), content=ft.Text(message, selectable=True), actions=actions)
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
    Hub.init(config)
    atexit.register(Hub.shutdown)
    ft.run(lambda page: SurveillanceApp(page, config))


if __name__ == "__main__":
    main()
