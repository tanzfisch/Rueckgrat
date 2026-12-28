import asyncio
from typing import Callable, Optional

import flet as ft

from rueckgrat_client.common import get_logger, API_MIN, API_VERSION
from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui.message_box import MessageBox
from .hub import Hub
from .hub_trust import HubTrust
from .client_update import ClientUpdate
logger = get_logger()


class HubStartupChecks:
    """#251/#285 the hub's certificate (trust on first use) and its version (the api it speaks, a newer build of the app),
    checked and asked the same way by the chat and the surveillance app: at the start, on every heartbeat and when the
    network settings switch to another hub"""
    HEARTBEAT_SECONDS = 10

    def __init__(self, page: ft.Page, update: ClientUpdate, version: Callable[[], str],
                 on_health: Optional[Callable[[], None]] = None, on_trusted: Optional[Callable[[], None]] = None):
        self._page = page
        self._update = update                   # #285 the app's self-update from the GitHub release of the hub's version
        self._version = version                 # this app's release, for the incompatible hub message
        self._on_health = on_health             # after every heartbeat, e.g. chat's capabilities
        self._on_trusted = on_trusted           # the user trusted a new certificate
        self._trust_check = asyncio.Lock()      # one certificate dialog at a time: start, heartbeat, hub switch
        self._compatibility = None              # the Hub.compatibility() the user was told about, None: not yet (new hub)

    def hub_changed(self):
        """the network settings switched to another hub: its compatibility is told again"""
        self._compatibility = None

    async def heartbeat(self, trust: bool = True):
        """one heartbeat: the certificate again when it is not checked yet or the hub was not reachable, then its health"""
        # #251 not reachable at the start, or the user forgot the pin: checked before anything else talks to it
        if trust and Hub.hub_trust().pending():
            await self.check_trust()
        await self.check_health()

    async def check_trust(self):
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
            if await MessageBox.open(self._page, message, title=t("auth.cert_new_title"), ok_text=t("auth.cert_trust")):
                Hub.trust_certificate()
                if self._on_trusted:
                    self._on_trusted()   # e.g. the login, built while the hub was not trusted: without its users
            else:
                Hub.decline_certificate()
        elif state == HubTrust.CHANGED:
            # #326 forget the old certificate here, then the new one is asked to be trusted
            if await MessageBox.open(self._page, f"The hub {trust.key()} shows a different certificate than the one trusted before, "
                                                f"the app does not connect to it.\n\ntrusted: SHA-256 {trust.pinned_fingerprint()}\n"
                                                f"shown now: SHA-256 {trust.fingerprint()}\n\n"
                                                f"Forget the old one only if the hub got a new certificate on purpose.",
                                     title=t("auth.cert_changed_title"), ok_text=t("auth.cert_forget_old")):
                Hub.forget_certificate()
                await self._ask_trust()
        elif state == HubTrust.INVALID:
            MessageBox.error(self._page, t("auth.cert_invalid_detail", hub=trust.key(), error=trust.error()), title=t("auth.cert_title"))

    async def check_health(self):
        """the hub's health off the ui loop (an unreachable hub takes up to 30 s), then what the app shows of it"""
        await asyncio.to_thread(Hub.check_health)
        if self._on_health:
            self._on_health()
        await self._check_compatibility()
        # #285 a newer build in the GitHub release of the hub's version: downloaded and installed beside the heartbeat,
        # also while the hub blocks this app's api (its update is the way out)
        self._page.run_task(self._update.check)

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
            logger.warning("the hub reports no api version, it is probably older than this app")
            self._page.show_dialog(ft.SnackBar(ft.Text(t("chat.legacy_hub_hint"))))
        elif Hub.is_blocked():
            logger.error(f"incompatible hub: api {Hub.hub_api()} (release {Hub.hub_version() or 'unknown'}), "
                         f"this app speaks {API_MIN} to {API_VERSION} (release {self._version()})")
            await Hub.close_connection()
            self._page.run_task(self._update.check, True)    # #285 the build of the hub's release, right away
            fix = t("chat.incompatible_hub_fix_hub") if state == Hub.TOO_OLD else t("chat.incompatible_hub_fix_chat")
            MessageBox.error(self._page, t("chat.incompatible_hub_detail", hub_api=Hub.hub_api(), hub_ver=Hub.hub_version() or t("common.unknown"), api_min=API_MIN, api_max=API_VERSION, chat_ver=self._version(), fix=fix), title=t("chat.incompatible_hub"))
        elif was_blocked and Hub.has_stored_session():
            await Hub.refresh_session()     # fits again: the stored session connects the websocket
