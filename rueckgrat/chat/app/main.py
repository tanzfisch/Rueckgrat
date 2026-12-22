import asyncio
import os
import sys
import time
import atexit
import platform
import flet as ft

from app.audio import Text_To_Speech
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.hub_trust import HubTrust
from rueckgrat_client.utils.client_update import ClientUpdate
from app.ui import (
    LoginPage,
    ContactsPage,
    ConversationsPage,
    ChatPage,
    ProfilePage,
    InitialSettingsPage,
    ContactWizard,
    UserProfileWizard,
    SettingsPage,
    TranslatePage,
    ImagePage,
    GalleryPage,
    TranscribePage,
    BackroomPage,
    CameraViewerPage,
)
from app.ui import theme
from app.ui.settings_page import chat_version
from app.ui.widgets import ImageOverlay, TextPreview, AudioPlayer, MessageBox, ConnectionBanner, AlarmBox

from rueckgrat_client.utils.camera_alarm_controller import CameraAlarmController
from app.utils import Paths, Notifier, KeepAlive, AndroidLocation, Capabilities, Backroom, ConversationStatus
from app.utils.config import RueckgratConfig, WindowPlacement
from app.utils.android_installer import AndroidInstaller

from rueckgrat_client.common import get_logger, set_log_level, API_MIN, API_VERSION
logger = get_logger()

TOKEN_REFRESH_SECONDS = 45 * 60

PAGES = {
    "login": LoginPage,
    "contacts": ContactsPage,
    "conversations": ConversationsPage,
    "chat": ChatPage,
    "profile": ProfilePage,
    "contact_wizz": ContactWizard,
    "user_profile_wizz": UserProfileWizard,
    "settings": SettingsPage,
    "initial_settings": InitialSettingsPage,
    "translate": TranslatePage,
    "image": ImagePage,
    "gallery": GalleryPage,
    "transcribe": TranscribePage,
    "backroom": BackroomPage,
    "cameras": CameraViewerPage,
}
ROOT_PAGES = {"login", "initial_settings", "contacts"}
MAX_STACK = 20


class Navigator:
    """what the pages get: navigator("chat", contact_id=1) opens a page, navigator.back() returns to the one before"""

    def __init__(self, navigate, back):
        self._navigate = navigate
        self.back = back

    def __call__(self, page_name: str, **kwargs):
        self._navigate(page_name, **kwargs)


class App:
    def __init__(self, page: ft.Page, config: RueckgratConfig):
        self.page = page
        self._config = config
        self.current_page = None
        self._current_name = None
        self._stack: list[tuple[str, dict]] = []
        self.navigator = Navigator(self.navigate, self.back)

        page.title = "Rueckgrat"
        page.padding = 0
        if self._is_desktop():
            self._restore_window()
            # desktop: closing the window asks first, like back on the last page
            page.window.prevent_close = True
            page.window.on_event = self._on_window_event

        page.on_route_change = self._on_route_change
        page.on_disconnect = self._on_disconnect

        # hub connection lost / back, shown above every page
        self.connection_banner = ConnectionBanner()
        page.overlay.append(self.connection_banner)
        Hub.register_connection_state(self._on_connection_state)
        Hub.register_hub_switch(lambda: page.run_task(self._hub_switched))
        self._trust_check = asyncio.Lock()     # one certificate dialog at a time: start, heartbeat, hub switch
        self._compatibility = None             # the Hub.compatibility() the user was told about, None: not yet (new hub)
        # #285 the app updates itself from the GitHub release of its hub, on the phone with the extension flet_apk_installer
        self._update = ClientUpdate.for_platform("chat", config, page, AndroidInstaller(page))

        page.run_task(self._start, config.has_config())

    def navigate(self, page_name: str, **kwargs):
        if page_name in ROOT_PAGES:
            self._stack.clear()
        if self._stack and self._stack[-1][0] == page_name:
            self._stack.pop()
        self._stack.append((page_name, kwargs))
        del self._stack[:-MAX_STACK]
        self._go(page_name)

    def back(self) -> bool:
        """to the page before, with the kwargs it had. False if there is none"""
        if len(self._stack) < 2:
            return False
        self._stack.pop()
        self._go(self._stack[-1][0])
        return True

    def _go(self, page_name: str):
        if page_name == self._current_name:
            self._show(page_name)
        else:
            self.page.navigate(f"/{page_name}")

    def create_page(self, name: str):
        cls = PAGES.get(name)
        if cls is None:
            raise ValueError(f"unknown page: {name}")
        return cls(self.navigator)

    def _on_route_change(self, e: ft.RouteChangeEvent):
        name = e.route.strip("/").split("?")[0] or "login"
        if name not in PAGES:
            name = "login"
        if not self._stack or self._stack[-1][0] != name:
            if len(self._stack) >= 2 and self._stack[-2][0] == name:
                self._stack.pop()
            else:
                if name in ROOT_PAGES:
                    self._stack.clear()
                self._stack.append((name, {}))
        self._show(name)

    def _show(self, name: str):
        if self.current_page:
            self.current_page.on_leave()

        self._current_name = name
        self.current_page = self.create_page(name)
        view = getattr(self.current_page, "view", None)
        if view is None:
            view = ft.View(
                route=f"/{name}",
                padding=0,
                controls=[
                    ft.SafeArea(
                        expand=True,
                        avoid_intrusions_top=True,
                        avoid_intrusions_bottom=True,
                        maintain_bottom_view_padding=True,
                        content=self.current_page,
                    )
                ],
            )

        # android system back button handler
        view.can_pop = False
        view.on_confirm_pop = self._on_system_back

        self.page.views.clear()
        self.page.views.append(view)
        self.page.update()
        self.current_page.on_enter(**self._stack[-1][1])

    def _header_go_back(self):
        """the back handler of the current page's header, None if it has no visible back button"""
        header = getattr(self.current_page, "header", None)
        if header is None or header.back_btn not in header.controls or not header.back_btn.visible:
            return None
        return header.on_go_back

    async def _on_system_back(self, e):
        view = e.control
        # back closes the full screen image or text file first, then goes back a page
        if ImageOverlay.close_open(self.page) or TextPreview.close_open(self.page) or AudioPlayer.close_open(self.page):
            await view.confirm_pop(False)
            return
        # a page can take the back itself first (chat: hides the keyboard)
        on_system_back = getattr(self.current_page, "on_system_back", None)
        if on_system_back and on_system_back():
            await view.confirm_pop(False)
            return
        go_back = self._header_go_back()
        if go_back and len(self._stack) >= 2:
            await view.confirm_pop(False)
            go_back()
            return
        # the last page of the stack: the pop stays pending until the user answers, ok exits the app
        self._confirm_exit(lambda ok: self.page.run_task(view.confirm_pop, ok))

    def _is_desktop(self) -> bool:
        return (not self.page.web) and sys.platform not in ("android", "ios")

    def _restore_window(self):
        placement = self._config.window_placement()
        if placement is not None and placement.is_on_screen(WindowPlacement.screens()):
            placement.apply(self.page.window)
            return
        self.page.window.width = WindowPlacement.DEFAULT_WIDTH
        self.page.window.height = WindowPlacement.DEFAULT_HEIGHT
        self.page.run_task(self.page.window.center)

    def _save_window(self):
        window = self.page.window
        if window.minimized or window.full_screen:
            return
        placement = WindowPlacement.from_window(window, self._config.window_placement())
        if placement is None:
            return
        try:
            self._config.save_window_placement(placement)
        except OSError as error:
            logger.warning(f"could not save the window position: {error}")

    def _on_window_event(self, e: ft.WindowEvent):
        if e.type in (
            ft.WindowEventType.MOVED,
            ft.WindowEventType.RESIZED,
            ft.WindowEventType.MAXIMIZE,
            ft.WindowEventType.UNMAXIMIZE,
        ):
            self._save_window()
        if e.type == ft.WindowEventType.CLOSE:
            self._save_window()
            self.page.run_task(self._destroy_window)

    async def _destroy_window(self):
        try:
            await self.page.window.destroy()
        except RuntimeError:
            pass

    def _confirm_exit(self, on_result):
        """the only way out of the app: on_result(True) once the user confirmed, False if not"""
        MessageBox.show(self.page, "Do you want to close Rueckgrat?", kind="question", ok_text="Exit", on_result=on_result)

    def _on_connection_state(self, state: str):
        self.connection_banner.on_state(self.page, state)
        if state == "rejected":
            self.page.run_task(self._session_expired)

    async def _start(self, has_config: bool):
        """#251 the hub's certificate first (trust on first use), the login page and the session talk to the hub.
        without a config the hub is checked by the heartbeat once the network settings are done"""
        if has_config:
            await self._check_trust()
        if has_config and Hub.has_stored_session():
            self.page.run_task(self._restore_session)
        else:
            self.navigate("login" if has_config else "initial_settings")
        await self._heartbeat_loop()

    async def _hub_switched(self):
        """#251 the network settings switched to another hub: its login page (the session was the old hub's), its
        certificate first, then its capabilities"""
        if self._current_name != "initial_settings":
            self.navigate("login")
        self._compatibility = None
        await self._check_trust()
        await self._check_health()

    async def _check_trust(self):
        """#251 checks the hub's certificate off the ui loop. a new one (LAN hub, first use): the user compares the
        fingerprint and trusts it or not. a changed or unusable one: an error, nothing connects.
        skipped while a check is running (its dialog may be open)"""
        if self._trust_check.locked():
            return
        async with self._trust_check:
            await self._ask_trust()

    async def _ask_trust(self):
        state = await asyncio.to_thread(Hub.check_trust)
        trust = Hub.hub_trust()
        if state == HubTrust.UNKNOWN:
            message = (f"This is the first connection to the hub {trust.key()}. Its certificate is not signed by a public "
                       f"authority, so check that its fingerprint is the one of your hub (rueckgrat-caddy.cert on the hub, "
                       f"openssl x509 -noout -fingerprint -sha256 -in rueckgrat-caddy.cert):\n\nSHA-256 {trust.fingerprint()}\n\n"
                       f"Trust it, and the app only connects to this hub while it shows this certificate.")
            if await MessageBox.open(self.page, message, title="New hub certificate", ok_text="Trust"):
                Hub.trust_certificate()
                if self._current_name == "login":
                    self.navigate("login")   # built while the hub was not trusted: without its users
            else:
                Hub.decline_certificate()
        elif state == HubTrust.CHANGED:
            # #326 like the surveillance app: forget the old certificate here, then the new one is asked to be trusted
            if await MessageBox.open(self.page, f"The hub {trust.key()} shows a different certificate than the one trusted before, "
                                                f"the app does not connect to it.\n\ntrusted: SHA-256 {trust.pinned_fingerprint()}\n"
                                                f"shown now: SHA-256 {trust.fingerprint()}\n\n"
                                                f"Forget the old one only if the hub got a new certificate on purpose.",
                                     title="Hub certificate changed", ok_text="Forget the old one"):
                Hub.forget_certificate()
                await self._ask_trust()
        elif state == HubTrust.INVALID:
            MessageBox.error(self.page, f"The certificate of the hub {trust.key()} can not be used: {trust.error()}\n\n"
                                        f"Connect with a name the certificate is made for (e.g. rueckgrat.hub) or renew it "
                                        f"on the hub.", title="Hub certificate")

    async def _restore_session(self):
        """stay logged in after a restart. hub not reachable: contacts anyway, the banner shows it and the heartbeat retries"""
        restored = await Hub.refresh_session()
        self.navigate("login" if restored is False else "contacts")

    async def _session_expired(self):
        restored = await Hub.refresh_session()
        if restored is not False:
            return
        await Hub.logout()
        self.navigate("login")
        MessageBox.error(self.page, "your session has expired, please log in again", title="Logged out")

    async def _heartbeat_loop(self):
        await self._check_health()      # right away: the capabilities before the first page is used
        while True:
            await asyncio.sleep(10)
            # #251 not reachable at the start, or the user forgot the pin: checked before anything else talks to it
            if Hub.hub_trust().pending() and self._current_name != "initial_settings":
                await self._check_trust()
            await self._check_health()

            if Hub.refresh_token and (not Hub.access_token or time.time() - Hub.token_time > TOKEN_REFRESH_SECONDS):
                if await Hub.refresh_session() is False:
                    await self._session_expired()

    async def _check_health(self):
        """the hub's health off the ui loop (an unreachable hub takes up to 30 s), then its capabilities show or hide the
        features (Capabilities) on the ui loop"""
        await asyncio.to_thread(Hub.check_health)
        Capabilities.update(Hub.capabilities, Hub.expected)
        await self._check_compatibility()
        # #285 a newer build in the GitHub release of the hub's version: downloaded and installed beside the heartbeat,
        # also while the hub blocks this chat's api (its update is the way out)
        self.page.run_task(self._update.check)

    async def _check_compatibility(self):
        """tells the user once per change of Hub.compatibility() (not every heartbeat, a new hub counts as a change).
        a hub that reports no api: a hint, nothing is blocked. too old or too new: an error, the websocket is closed and
        no login works (Hub.is_blocked), until the hub fits again"""
        state = Hub.compatibility()
        if state in (Hub.UNKNOWN, self._compatibility):
            return
        was_blocked = self._compatibility in (Hub.TOO_OLD, Hub.TOO_NEW)
        self._compatibility = state
        if state == Hub.LEGACY:
            logger.warning("the hub reports no api version, it is probably older than this chat")
            self.page.show_dialog(ft.SnackBar(ft.Text("This hub does not report its version, it is probably older than "
                                                      "this chat. Update it if something does not work.")))
        elif Hub.is_blocked():
            logger.error(f"incompatible hub: api {Hub.hub_api()} (release {Hub.hub_version() or 'unknown'}), "
                         f"this chat speaks {API_MIN} to {API_VERSION} (release {chat_version()})")
            await Hub.close_connection()
            self.page.run_task(self._update.check, True)    # #285 the build of the hub's release, right away
            fix = "Update the hub to this chat's release." if state == Hub.TOO_OLD else "Update the chat to the hub's release."
            MessageBox.error(self.page, f"The hub speaks API {Hub.hub_api()} (release {Hub.hub_version() or 'unknown'}), "
                                        f"this chat speaks API {API_MIN} to {API_VERSION} (release {chat_version()}). "
                                        f"{fix} Login and the connection stay blocked until then.", title="Incompatible hub")
        elif was_blocked and Hub.has_stored_session():
            await Hub.refresh_session()     # fits again: the stored session connects the websocket

    async def _on_disconnect(self, e):
        await Hub.stop_websocket()


def get_image(image_filename: str) -> str:
    if not image_filename:
        logger.error(f"invalid parameter: {image_filename}")
        return
    try:
        image_path = Paths.get_image_path() / image_filename
        if not image_path.exists():
            Hub.download_file(f"images/{image_filename}", Paths.get_image_path(),
                              callback=lambda: Notifier.notify("Image ready", "A new image was generated"))
    except Exception as e:
        logger.error(f"failed to handle incomming image: {repr(e)}")


def on_incomming_message(msg: dict):
    try:
        if "image" in msg:
            filename = msg["image"].get("filename")
            if filename:
                get_image(filename)
        if "generated_image" in msg:
            filename = msg["generated_image"].get("filename")
            if filename:
                get_image(filename)
        if "chat" in msg and msg["chat"].get("role") == "assistant":
            if msg["chat"].get("alarm"):    # #170 a task with its alarm: rings
                AlarmBox.show(msg["chat"].get("content", ""))
            else:
                Notifier.notify("Reply ready", msg["chat"].get("content", ""))
        if "camera_alert" in msg:       # #287/#310 a surveillance event alarm
            CameraAlarmController.handle_alert(msg["camera_alert"])
        if "camera_alarm_cleared" in msg:
            CameraAlarmController.handle_cleared(msg["camera_alarm_cleared"])
        if "error" in msg:
            error = msg["error"]
            logger.error(f"[{error['src']}] {error['msg']}")
        if "warning" in msg:
            warning = msg["warning"]
            logger.warning(f"[{warning['src']}] {warning['msg']}")
    except Exception as e:
        logger.error(f"failed to handle incomming message: {e}")


def main():
    config = RueckgratConfig()
    set_log_level(config.log_level)

    logger.debug(
        f"platform: {platform.system()}"
    )

    Hub.init(config)

    if sys.platform != "android":
        atexit.register(Text_To_Speech.kill_current_speech)
        atexit.register(Hub.shutdown)

    Hub.register_incomming_message(on_incomming_message)
    Backroom.attach()   # #215 the jobs and passes of the Backroom, from the hub's snapshot and job_update
    ConversationStatus.attach()     # #244 the last status of each conversation, shown again when it is opened

    def flet_main(page: ft.Page):
        theme.apply_theme(page, config.theme, config.font_scale)
        Text_To_Speech.attach(page)
        Notifier.attach(page)
        CameraAlarmController.attach(page)
        AlarmBox.attach(page)
        KeepAlive.attach(page)
        AndroidLocation.attach(page)
        page.padding = 0
        # once per process on the desktop, on Android again for every reopen while the process lives on (#251)
        logger.info(f"session start, pid {os.getpid()}, config set up: {config.has_config()}")
        App(page, config)

    ft.run(flet_main)
    Hub.unregister_incomming_message(on_incomming_message)
    Backroom.detach()
    ConversationStatus.detach()


if __name__ == "__main__":
    main()