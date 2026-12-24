import asyncio
"""#286 chat's settings: the sections shared with the surveillance app (Account, Preferences, Network, Appearance,
Credits, Licenses, in rueckgrat_client) and chat's own (Profile, the network drive, the voice and chat input preferences)"""
import flet as ft
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import Header, ProfileImageView, VoiceSelector, CopyButton, MessageBox
from app.utils import RueckgratConfig, Hub, Capabilities, AndroidLocation
from app.audio import Text_To_Speech
from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui.account_settings_page import AccountSettingsPage
from rueckgrat_client.ui.appearance_settings_page import AppearanceSettingsPage
from rueckgrat_client.ui.doc_settings_page import DocSettingsPage
from rueckgrat_client.ui.network_settings_page import NetworkSettingsPage
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.ui.settings_view import SettingsView


def chat_version() -> str:
    return DocSettingsPage.release_version()


def timezone_options(timezone: str) -> list:
    return PreferencesSettingsPage.timezone_options(timezone)


def _file_share(share: dict) -> ft.Column:
    """the network drive (the hub's file share, Hub.get_file_share): what the user must do first, then each shared
    contact's name and address to copy"""
    contacts = [ft.Column([ft.Text(contact["name"], weight=ft.FontWeight.BOLD),
                           ft.Row([ft.Text(contact["address"], no_wrap=False, selectable=True, expand=True),
                                   CopyButton(contact["address"])], vertical_alignment=ft.CrossAxisAlignment.CENTER)],
                          spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
                for contact in share["contacts"]]
    return SettingsSection(
        t("settings.network.drive_title", title=share["title"]),
        ft.Text(t("settings.network.drive_hint"), color=theme.TEXT_DIM, size=12),
        *[ft.Text(note, color=theme.TEXT_DIM, size=12, no_wrap=False) for note in share["notes"]],
        *(contacts or [ft.Text(t("settings.network.drive_empty"), color=theme.TEXT_DIM, size=12)]),
    )


class ProfileSettingsPage(ft.Column):
    """who the user is to the contacts: name, look and backstory"""
    def __init__(self, navigator):
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.navigator = navigator
        self.controls = [
            SettingsSection(
                t("settings.profile.title"),
                *self._profile_summary(),
                ft.Button(t("settings.profile.edit"), on_click=self.on_click_user_profile, style=theme.STYLES["button"]["style"]),
            ),
        ]

    @staticmethod
    def _profile_summary() -> list:
        # the settings page is built on every visit (including back from edit profile), so this is the stored profile
        data = Hub.get_user_data() or {}
        profile = data.get("profile") or {}
        name = (profile.get("name") or "").strip()
        attributes = [
            profile.get("gender")
        ]
        attributes = ", ".join(str(a) for a in attributes if a)
        backstory = (profile.get("backstory") or "").strip()

        image = ft.Row(
            [ProfileImageView(file_key=data.get("profile_image_key"), gender=profile.get("gender"))],
            alignment=ft.MainAxisAlignment.CENTER,
        )
        texts = [image]
        if name:
            texts.append(ft.Text(name, weight=ft.FontWeight.BOLD))
        if attributes:
            texts.append(ft.Text(attributes))
        if backstory:
            texts.append(ft.Text(backstory, color=theme.TEXT_DIM, size=12, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS))
        if not (name or attributes or backstory):
            texts.append(ft.Text(t("settings.profile.empty"), color=theme.TEXT_DIM, size=12))
        return texts

    def on_click_user_profile(self, e=None):
        self.navigator("user_profile_wizz")


class TtsVoicePreference(ft.Column):
    """the user's voice for audio files the AI makes (the hub's text_to_speech), "use contact's voice" by default:
    a VoiceSelector like the contact profile's, saved on the hub (Hub.set_tts_voice)"""
    NO_VOICE_TEXT = "use contact's voice"

    def __init__(self):
        super().__init__(spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._selector = VoiceSelector(Hub.get_predefined_voices(), on_play_sample=Text_To_Speech.play_voice_sample,
                                       no_voice_text=t("settings.preferences.tts_voice_none"))
        voice = Hub.get_tts_voice()     # None: the hub can't be reached, the select stays at the contact's voice
        self._saved_voice_id = voice or ""
        if voice:
            self._selector.set_current_voice(voice)
        self._saved_voice_key = self._selector.voice_select.value
        self._saved_voice_bytes = self._selector.voice_file_bytes
        self.controls = SettingsSection(
            t("settings.preferences.tts_voice"),
            ft.Text(t("settings.preferences.tts_voice_hint"), color=theme.TEXT_DIM, size=12),
            self._selector,
        ).controls

    @property
    def selector(self) -> VoiceSelector:
        return self._selector

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def has_unsaved_changes(self) -> bool:
        return (
            self._selector.voice_select.value != self._saved_voice_key
            or self._selector.voice_file_bytes != self._saved_voice_bytes
        )

    def discard_changes(self) -> None:
        self._selector.set_current_voice(self._saved_voice_id)
        self._saved_voice_key = self._selector.voice_select.value
        self._saved_voice_bytes = self._selector.voice_file_bytes
        if self._current_page() is not None:
            self._selector.update()

    def save(self) -> bool:
        if not self.has_unsaved_changes():
            return True
        page = self._current_page()
        selection = self._selector.get_voice()
        voice_id = Hub.voice_of(selection)
        if voice_id is None:
            MessageBox.error(page, t("settings.preferences.tts_voice_store_error"), title=t("settings.preferences.tts_voice_not_saved"))
            return False
        error = Hub.set_tts_voice(voice_id)
        if error:
            MessageBox.error(page, error, title=t("settings.preferences.tts_voice_not_saved"))
            return False
        # an upload or a predefined voice is stored now: keep its uuid, a fresh list maps it back to its predefined entry
        self._saved_voice_id = voice_id or ""
        self._selector.set_current_voice(voice_id, Hub.get_predefined_voices() if voice_id else None)
        self._saved_voice_key = self._selector.voice_select.value
        self._saved_voice_bytes = self._selector.voice_file_bytes
        if page is not None:
            self._selector.update()
        return True


class LocationPreference(ft.Column):
    """#265 the user's location for localizing web searches only: manual override on all platforms, plus phone GPS on Android"""

    def __init__(self):
        super().__init__(spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        info = Hub.get_location()
        self._saved_location = info["location"] if info["source"] == "setting" else ""
        self._status = ft.Text(self._status_text(info), color=theme.TEXT_DIM, size=12)
        self._location_edit = ft.TextField(
            label=t("settings.preferences.location_label"),
            hint_text=t("settings.preferences.location_example"),
            value=self._saved_location,
            **theme.STYLES["field"],
        )
        buttons = [
            ft.Button(t("settings.preferences.location_clear"), on_click=self.on_click_clear, style=theme.STYLES["button"]["style"]),
        ]
        if AndroidLocation.is_available():
            buttons.append(ft.Button(t("settings.preferences.location_phone"), on_click=self.on_click_phone_location,
                                     style=theme.STYLES["button"]["style"]))
        self.controls = SettingsSection(
            t("settings.preferences.location"),
            ft.Text(t("settings.preferences.location_hint"), color=theme.TEXT_DIM, size=12),
            self._status,
            self._location_edit,
            *buttons,
        ).controls

    @staticmethod
    def _status_text(info: dict) -> str:
        location = info.get("location") or ""
        source = info.get("source") or ""
        device = info.get("device_location") or ""
        if source == "setting" and location:
            extra = t("settings.preferences.location_phone_extra", device=device) if device else ""
            return t("settings.preferences.location_manual", location=location, extra=extra)
        if source == "device" and location:
            return t("settings.preferences.location_device", location=location)
        return t("settings.preferences.location_none")

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _refresh_view(self, info: dict):
        self._status.value = self._status_text(info)
        self._location_edit.value = info["location"] if info["source"] == "setting" else ""
        if self._current_page() is not None:
            self.update()

    def has_unsaved_changes(self) -> bool:
        return (self._location_edit.value or "").strip() != self._saved_location

    def discard_changes(self) -> None:
        self._location_edit.value = self._saved_location
        if self._current_page() is not None:
            self.update()

    def save(self) -> bool:
        if not self.has_unsaved_changes():
            return True
        page = self._current_page()
        value = (self._location_edit.value or "").strip()
        error = Hub.set_location(value or None)
        if error:
            MessageBox.error(page, error, title=t("settings.preferences.location_not_saved"))
            return False
        info = Hub.get_location()
        self._saved_location = info["location"] if info["source"] == "setting" else ""
        self._refresh_view(info)
        return True

    def on_click_clear(self, e=None):
        self._location_edit.value = ""
        if self._current_page() is not None:
            self._location_edit.update()

    def on_click_phone_location(self, e=None):
        page = self._current_page()
        if page is not None:
            page.run_task(self._use_phone_location)

    async def _use_phone_location(self):
        location, error = await AndroidLocation.refresh(ask_permission=True, force=True)
        page = self._current_page()
        if error:
            if page is not None:
                MessageBox.error(page, error, title=t("settings.preferences.location_phone_title"))
            return
        clear_error = await asyncio.to_thread(Hub.set_location, None)
        page = self._current_page()
        if clear_error:
            if page is not None:
                MessageBox.error(page, clear_error, title=t("settings.preferences.location_phone_title"))
            return
        info = await asyncio.to_thread(Hub.get_location)
        self._saved_location = info["location"] if info["source"] == "setting" else ""
        self._refresh_view(info)
        shown = info["location"] or location
        text = t("settings.preferences.location_phone_using", location=shown) if shown else t("settings.preferences.location_phone_updated")
        if page is not None:
            MessageBox.show(page, text, title=t("settings.preferences.location_phone_title"))


class GitHubTokenPreference(ft.Column):
    """#335 per-user dedicated agent GitHub token: stored server-side on the Hub, never fetched back or shown.
    auto-saves on blur or Enter with no Save button"""

    def __init__(self):
        super().__init__(spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._has_token = Hub.has_github_token()
        self._status = ft.Text(self._status_text(self._has_token), color=theme.TEXT_DIM, size=12)
        self._token_edit = ft.TextField(
            label=t("settings.preferences.github_token_label"),
            hint_text=t("settings.preferences.github_token_placeholder"),
            value="",
            password=True,
            can_reveal_password=True,
            on_submit=self._on_token_commit,
            on_blur=self._on_token_commit,
            **theme.STYLES["field"],
        )
        self._clear_button = ft.Button(
            t("settings.preferences.github_token_clear"),
            on_click=self.on_click_clear,
            visible=self._has_token,
            style=theme.STYLES["button"]["style"],
        )
        self.controls = SettingsSection(
            t("settings.preferences.github_token"),
            ft.Text(t("settings.preferences.github_token_hint"), color=theme.TEXT_DIM, size=12),
            self._status,
            self._token_edit,
            self._clear_button,
        ).controls

    @staticmethod
    def _status_text(has_token: bool) -> str:
        return t("settings.preferences.github_token_configured") if has_token else t("settings.preferences.github_token_none")

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _refresh_view(self) -> None:
        self._status.value = self._status_text(self._has_token)
        self._clear_button.visible = self._has_token
        if self._current_page() is not None:
            self.update()

    def _on_token_commit(self, e=None) -> bool:
        return self.save()

    def has_unsaved_changes(self) -> bool:
        return bool((self._token_edit.value or "").strip())

    def discard_changes(self) -> None:
        self._token_edit.value = ""
        self._refresh_view()

    def save(self) -> bool:
        value = (self._token_edit.value or "").strip()
        if not value:
            return True
        page = self._current_page()
        error = Hub.set_github_token(value)
        if error:
            if page is not None:
                MessageBox.error(page, error, title=t("settings.preferences.github_token_not_saved"))
            return False
        self._token_edit.value = ""
        self._has_token = True
        self._refresh_view()
        return True

    def on_click_clear(self, e=None) -> bool:
        page = self._current_page()
        error = Hub.clear_github_token()
        if error:
            if page is not None:
                MessageBox.error(page, error, title=t("settings.preferences.github_token_not_saved"))
            return False
        self._token_edit.value = ""
        self._has_token = False
        self._refresh_view()
        return True


class ChatPreferencesSettingsPage(PreferencesSettingsPage):
    """the shared Preferences (language, timezone, updates) with chat's own: websearch location, the voice of made audio
    files (on the hub) and the chat input (this device)"""
    def __init__(self, on_language_changed=None):
        config = RueckgratConfig()
        self._saved_enter_sends = bool(config.enter_sends)
        # stored on this device only, saved with the page's Save button
        self.enter_sends_switch = ft.Switch(value=self._saved_enter_sends)
        # #265 localizes web searches only (manual override on all platforms, phone GPS on Android)
        self._location = LocationPreference()
        # #335 per-user dedicated agent GitHub token stored server-side on the Hub (auto-saves on blur/submit)
        self._github_token = GitHubTokenPreference()
        # the voice audio files are made with (text_to_speech on the hub), none: each contact's own. offered like a contact's voice
        self._tts_voice = TtsVoicePreference()
        super().__init__(config, [
            self._location,
            self._github_token,
            Capabilities.bind(self._tts_voice, "tts"),     # only while the hub can speak
            SettingsSection(
                t("settings.preferences.chat"),
                ft.Text(t("settings.preferences.chat_hint"), color=theme.TEXT_DIM, size=12),
                # a switch label doesn't wrap, a Text next to it does
                ft.Row([self.enter_sends_switch, ft.Text(t("settings.preferences.enter_sends"), expand=True)]),
            ),
        ], on_language_changed=on_language_changed)

    def has_unsaved_changes(self) -> bool:
        return (
            super().has_unsaved_changes()
            or self._location.has_unsaved_changes()
            or self._github_token.has_unsaved_changes()
            or self._tts_voice.has_unsaved_changes()
            or bool(self.enter_sends_switch.value) != self._saved_enter_sends
        )

    def discard_changes(self) -> None:
        self._location.discard_changes()
        self._github_token.discard_changes()
        self._tts_voice.discard_changes()
        self.enter_sends_switch.value = self._saved_enter_sends
        super().discard_changes()

    def _save_extra(self) -> tuple[bool, bool]:
        changed = False
        if self._location.has_unsaved_changes():
            if not self._location.save():
                return False, False
            changed = True
        if self._github_token.has_unsaved_changes():
            if not self._github_token.save():
                return False, False
            changed = True
        if self._tts_voice.has_unsaved_changes():
            if not self._tts_voice.save():
                return False, False
            changed = True
        enter_sends = bool(self.enter_sends_switch.value)
        if enter_sends != self._saved_enter_sends:
            self._config.enter_sends = enter_sends
            self._saved_enter_sends = enter_sends
            changed = True
        return True, changed


class SettingsPage(BasePage):
    def __init__(self, navigator):
        super().__init__(navigator)

        self.header = Header(navigator, False, True)
        self.header.on_go_back = self._on_back_clicked

        logged_in = bool(Hub.access_token)
        # before login only the hub connection can be set
        # the hub's file share once logged in (none: no section)
        share = Hub.get_file_share() if logged_in else None
        self.pages = {"Network": NetworkSettingsPage(RueckgratConfig(), [_file_share(share)] if share else None)}
        if logged_in:
            self.pages = {
                "Profile": ProfileSettingsPage(self.navigator),
                "Account": AccountSettingsPage(lambda: self.navigator("login")),
                "Preferences": ChatPreferencesSettingsPage(on_language_changed=self.on_mode_changed),
                **self.pages,
            }
        else:
            self.pages["Network"].on_ok = self.on_go_back
        # with or without login
        self.pages["Appearance"] = AppearanceSettingsPage(RueckgratConfig(), self.on_mode_changed)
        self.pages["Credits"] = DocSettingsPage("CREDITS.md")
        self.pages["Licenses"] = DocSettingsPage("THIRD_PARTY_LICENSES.md")

        tab_labels = {
            "Profile": t("settings.tab.profile"),
            "Account": t("settings.tab.account"),
            "Preferences": t("settings.tab.preferences"),
            "Network": t("settings.tab.network"),
            "Appearance": t("settings.tab.appearance"),
            "Credits": t("settings.tab.credits"),
            "Licenses": t("settings.tab.licenses"),
        }
        # not named view: chat's navigator takes a page's view as its ft.View
        self._settings_view = SettingsView(self.header, self.pages, labels=tab_labels)
        self.controls = [self._settings_view]

    def _on_back_clicked(self, e=None):
        self._settings_view.confirm_leave(self.on_go_back)

    def on_go_back(self, e=None):
        if not self.navigator.back():
            self.navigator("contacts" if Hub.access_token else "login")

    def on_enter(self, tab: str | None = None, **kwargs):
        if tab in self.pages:
            self._settings_view.select(tab)

    def on_mode_changed(self, tab: str = "Appearance"):
        # every page is built anew with the new colours, this one opens on the target tab again
        self.navigator("settings", tab=tab)
