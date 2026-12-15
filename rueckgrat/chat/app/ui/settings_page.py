import os
from pathlib import Path
import flet as ft
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import RowSelector, Header, MessageBox, ProfileImageView, VoiceSelector, CopyButton
from app.utils import RueckgratConfig, Hub, Capabilities
from app.audio import Text_To_Speech
from rueckgrat_client.common import Utils

# common IANA zones, east to west. the hub accepts any IANA name, one not listed here is added when it is the stored one
TIMEZONES = [
    "Pacific/Auckland", "Australia/Sydney", "Asia/Tokyo", "Asia/Shanghai", "Asia/Singapore", "Australia/Perth",
    "Asia/Kolkata", "Asia/Dubai", "Europe/Moscow", "Europe/Istanbul", "Africa/Johannesburg", "Europe/Berlin",
    "Europe/London", "UTC", "America/Sao_Paulo", "America/New_York", "America/Chicago", "America/Denver",
    "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu",
]


def timezone_options(timezone: str) -> list:
    # the stored zone is added in front when it is not one of the common ones
    timezones = TIMEZONES if timezone in TIMEZONES or not timezone else [timezone, *TIMEZONES]
    return [ft.DropdownOption(key=tz, text=tz) for tz in timezones]


# Credits and Licenses show files from the project root. a source checkout reads them there,
# the apk from assets/, where install.sh copies them before flet build
ASSETS_DIR = os.getenv("FLET_ASSETS_DIR") or "assets"
_HERE = Path(__file__).resolve()
REPO_ROOT = _HERE.parents[4] if len(_HERE.parents) > 4 else None   # chat/app/ui/settings_page.py -> project root


def _read_doc(name: str) -> str:
    for folder in (REPO_ROOT, Path(ASSETS_DIR)):
        if folder and (folder / name).is_file():
            return (folder / name).read_text(encoding="utf-8")
    return ""


def chat_version() -> str:
    return Utils.release_version(REPO_ROOT, Path(ASSETS_DIR))


def _section(title: str, *controls) -> ft.Column:
    # same heading style as the sections of the contact profile page
    heading = ft.Text(title, style=theme.STYLES["section_heading"])
    return ft.Column([heading, *controls], spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _file_share(share: dict) -> ft.Column:
    """the network drive (the hub's file share, Hub.get_file_share): what the user must do first, then each shared
    contact's name and address to copy"""
    contacts = [ft.Column([ft.Text(contact["name"], weight=ft.FontWeight.BOLD),
                           ft.Row([ft.Text(contact["address"], no_wrap=False, selectable=True, expand=True),
                                   CopyButton(contact["address"])], vertical_alignment=ft.CrossAxisAlignment.CENTER)],
                          spacing=0, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
                for contact in share["contacts"]]
    return _section(
        f"Network drive ({share['title']})",
        ft.Text("your contacts' files on your computer, log in with your hub user and password", color=theme.TEXT_DIM, size=12),
        *[ft.Text(note, color=theme.TEXT_DIM, size=12, no_wrap=False) for note in share["notes"]],
        *(contacts or [ft.Text("no shared files yet", color=theme.TEXT_DIM, size=12)]),
    )


class NetworkSettingsPage(ft.Column):
    def __init__(self, share: dict | None = None):
        """share: the hub's file share (logged in, Hub.get_file_share), its section below the hub connection"""
        # same layout as the profile tab: scrolls, fields and buttons share the width
        super().__init__(expand=True, spacing=28, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.on_ok = None
        self.config = RueckgratConfig()

        self.host_input = ft.TextField(label="Host", value=self.config.host, **theme.STYLES["field"])
        self.port_input = ft.TextField(label="Port", value=self.config.port, **theme.STYLES["field"])
        self._certificate_section = self._certificate()

        self.controls = [
            _section(
                "Hub connection",
                ft.Text("host name or IP address and port of your Rueckgrat hub", color=theme.TEXT_DIM, size=12),
                self.host_input,
                self.port_input,
                ft.Button("Save", on_click=self._ok, style=theme.STYLES["button"]["style"]),
            ),
            *self._certificate_section,
            *([_file_share(share)] if share else []),
        ]

    def _certificate(self) -> list:
        """#251 the certificate pinned for the connected hub and a way to forget it, nothing for a public one"""
        trust = Hub.hub_trust()
        fingerprint = trust.pinned_fingerprint() if trust else ""
        if not fingerprint:
            return []
        return [_section(
            "Hub certificate",
            ft.Text(f"the app trusts only this certificate for {trust.key()}, other hubs keep their own",
                    color=theme.TEXT_DIM, size=12, no_wrap=False),
            ft.Row([ft.Text(f"SHA-256 {fingerprint}", size=12, no_wrap=False, selectable=True, expand=True),
                    CopyButton(fingerprint)], vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Button("Forget certificate", on_click=self._forget_certificate, style=theme.STYLES["button"]["style"]),
        )]

    def _forget_certificate(self, e=None):
        message = (f"Forget the certificate of {Hub.hub_trust().key()}? Only do this when the hub got a new certificate. "
                   f"The app asks again to trust the certificate the hub shows next.")
        MessageBox.confirm(self.page, message, self._forgotten, title="Forget certificate", ok_text="Forget")

    def _forgotten(self):
        Hub.forget_certificate()
        self.controls = [c for c in self.controls if c not in self._certificate_section]
        self._certificate_section = []
        self.update()

    def _ok(self, e=None):
        self.config.host = self.host_input.value or ""
        self.config.port = self.port_input.value or ""
        self.page.run_task(Hub.switch_hub)     # #251 another hub is used right away
        if self.on_ok:
            self.on_ok()


class ProfileSettingsPage(ft.Column):
    """who the user is to the contacts: name, look and backstory"""
    def __init__(self, navigator):
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=28, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.navigator = navigator
        self.controls = [
            _section(
                "Profile",
                *self._profile_summary(),
                ft.Button("edit profile", on_click=self.on_click_user_profile, style=theme.STYLES["button"]["style"]),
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
            texts.append(ft.Text("no profile yet", color=theme.TEXT_DIM, size=12))
        return texts


    def on_click_user_profile(self, e=None):
        self.navigator("user_profile_wizz")


class AccountSettingsPage(ft.Column):
    """login and the details the hub keeps: email, password, logout"""
    def __init__(self, navigator):
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=28, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.navigator = navigator
        # optional, the hub only checks the format
        self.email_edit = ft.TextField(label="Email (optional)", value=Hub.get_email(), **theme.STYLES["field"])
        self.current_pass_edit = ft.TextField(label="Current password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.new_pass_edit = ft.TextField(label="New password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.confirm_pass_edit = ft.TextField(label="Confirm new password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.controls = [
            _section(
                "User name",
                ft.Text(Hub.get_user_name() or "unknown", weight=ft.FontWeight.BOLD),   # the login name, can't be changed
            ),
            _section(
                "Email",
                self.email_edit,
                ft.Button("save email", on_click=self.on_click_save_email, style=theme.STYLES["button"]["style"]),
            ),
            _section(
                "Password",
                self.current_pass_edit,
                self.new_pass_edit,
                self.confirm_pass_edit,
                ft.Button("change password", on_click=self.on_click_change_password, style=theme.STYLES["button"]["style"]),
            ),
            # the session action, kept apart from the account settings
            ft.Column([
                ft.Divider(color=theme.SURFACE_3),
                ft.Button("logout", on_click=self.on_click_logout, style=theme.STYLES["button"]["style"]),
            ], spacing=20, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
        ]

    def on_click_save_email(self, e=None):
        error = Hub.set_email(self.email_edit.value or "")
        if error:
            MessageBox.error(self.page, error, title="Email not saved")
            return
        MessageBox.show(self.page, "your email has been saved", title="Email saved")

    def on_click_change_password(self, e=None):
        if self.new_pass_edit.value != self.confirm_pass_edit.value:
            MessageBox.error(self.page, "the new passwords do not match", title="Password not changed")
            return
        error = Hub.change_password(self.current_pass_edit.value or "", self.new_pass_edit.value or "")
        if error:
            MessageBox.error(self.page, error, title="Password not changed")
            return
        for edit in (self.current_pass_edit, self.new_pass_edit, self.confirm_pass_edit):
            edit.value = ""
        self.update()
        MessageBox.show(self.page, "your password has been changed", title="Password changed")

    def on_click_logout(self, e=None):
        self.page.run_task(self._logout)

    async def _logout(self):
        await Hub.logout()
        self.navigator("login")


class PreferencesSettingsPage(ft.Column):
    """how the app behaves for the user: timezone and the voice of made audio files (on the hub), chat input (this device)"""
    def __init__(self, navigator):
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=28, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.navigator = navigator
        # the companions of all contacts plan their day and keep quiet hours in it
        timezone = Hub.get_timezone()   # "" if the hub can't be reached, then nothing is selected
        self.timezone_edit = ft.Dropdown(label="Timezone", value=timezone or None,
                                         options=timezone_options(timezone), **theme.STYLES["field"])
        # stored on this device only, saved on change
        self.enter_sends_switch = ft.Switch(value=RueckgratConfig().enter_sends, on_change=self.on_enter_sends_changed)
        # #285 the app updates itself from the GitHub release of its hub, this device only
        self.auto_update_switch = ft.Switch(value=RueckgratConfig().auto_update, on_change=self.on_auto_update_changed)
        # the voice audio files are made with (text_to_speech on the hub), none: each contact's own. offered like a contact's voice
        self._tts_voice = TtsVoicePreference()
        self.controls = [
            _section(
                "Timezone",
                self.timezone_edit,
                ft.Button("save timezone", on_click=self.on_click_save_timezone, style=theme.STYLES["button"]["style"]),
                ft.Button("use device timezone", on_click=self.on_click_device_timezone, style=theme.STYLES["button"]["style"]),
            ),
            Capabilities.bind(self._tts_voice, "tts"),     # only while the hub can speak
            _section(
                "Chat",
                ft.Text("when off, ctrl+enter sends", color=theme.TEXT_DIM, size=12),
                # a switch label doesn't wrap, a Text next to it does
                ft.Row([self.enter_sends_switch, ft.Text("Enter sends the message (shift+enter for a new line)", expand=True)]),
            ),
            _section(
                "Updates",
                ft.Row([self.auto_update_switch, ft.Text("Update the app when a new build for the hub's release is there", expand=True)]),
            ),
        ]

    def on_click_save_timezone(self, e=None):
        if not self.timezone_edit.value:
            MessageBox.error(self.page, "please choose a timezone", title="Timezone not saved")
            return
        error = Hub.set_timezone(self.timezone_edit.value)
        if error:
            MessageBox.error(self.page, error, title="Timezone not saved")
            return
        MessageBox.show(self.page, "your timezone has been saved", title="Timezone saved")

    def on_click_device_timezone(self, e=None):
        """drops the saved timezone, the hub follows this device's again (it gets it at each login)"""
        error = Hub.clear_timezone()
        if error:
            MessageBox.error(self.page, error, title="Timezone not changed")
            return
        timezone = Hub.get_timezone()
        self.timezone_edit.options = timezone_options(timezone)
        self.timezone_edit.value = timezone or None
        self.timezone_edit.update()
        MessageBox.show(self.page, "your timezone follows this device again", title="Timezone changed")

    def on_enter_sends_changed(self, e=None):
        RueckgratConfig().enter_sends = self.enter_sends_switch.value

    def on_auto_update_changed(self, e=None):
        RueckgratConfig().auto_update = self.auto_update_switch.value


class TtsVoicePreference(ft.Column):
    """the user's voice for audio files the AI makes (the hub's text_to_speech), "use contact's voice" by default:
    a VoiceSelector like the contact profile's, saved on the hub (Hub.set_tts_voice)"""
    NO_VOICE_TEXT = "use contact's voice"

    def __init__(self):
        super().__init__(spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._selector = VoiceSelector(Hub.get_predefined_voices(), on_play_sample=Text_To_Speech.play_voice_sample,
                                       no_voice_text=self.NO_VOICE_TEXT)
        voice = Hub.get_tts_voice()     # None: the hub can't be reached, the select stays at the contact's voice
        if voice:
            self._selector.set_current_voice(voice)
        self.controls = _section(
            "Audio files",
            ft.Text("the voice audio files are spoken with when the AI makes them for you", color=theme.TEXT_DIM, size=12),
            self._selector,
            ft.Button("save voice", on_click=self.on_click_save, style=theme.STYLES["button"]["style"]),
        ).controls

    @property
    def selector(self) -> VoiceSelector:
        return self._selector

    def on_click_save(self, e=None):
        selection = self._selector.get_voice()
        voice_id = Hub.voice_of(selection)
        if voice_id is None:
            MessageBox.error(self.page, "the voice could not be stored on the hub", title="Voice not saved")
            return
        error = Hub.set_tts_voice(voice_id)
        if error:
            MessageBox.error(self.page, error, title="Voice not saved")
            return
        # an upload or a predefined voice is stored now: keep its uuid, a fresh list maps it back to its predefined entry
        self._selector.set_current_voice(voice_id, Hub.get_predefined_voices() if voice_id else None)
        self._selector.update()
        text = "audio files are spoken with this voice" if voice_id else "audio files are spoken with the contact's voice"
        MessageBox.show(self.page, text, title="Voice saved")


class AppearanceSettingsPage(ft.Column):
    """light or dark mode and the text size, stored on this device (also used before login)"""
    def __init__(self, on_mode_changed):
        super().__init__(expand=True, spacing=28, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.on_mode_changed = on_mode_changed
        self.dark_switch = ft.Switch(value=theme.is_dark(), on_change=self.on_dark_changed)
        options = [ft.DropdownOption(key=str(scale), text=f"{name} ({round(scale * 100)}%)") for name, scale in theme.FONT_SCALES.items()]
        if theme.font_scale not in theme.FONT_SCALES.values():
            options.append(ft.DropdownOption(key=str(theme.font_scale), text=f"custom ({round(theme.font_scale * 100)}%)"))
        self.font_scale_edit = ft.Dropdown(label="Text size", value=str(theme.font_scale), options=options,
                                           on_select=self.on_font_scale_changed, **theme.STYLES["field"])
        self.controls = [
            _section(
                "Mode",
                ft.Text("stored on this device", color=theme.TEXT_DIM, size=12),
                ft.Row([self.dark_switch, ft.Text("Dark mode", expand=True)]),
            ),
            _section(
                "Text size",
                ft.Text("on top of the system's text size, stored on this device", color=theme.TEXT_DIM, size=12),
                self.font_scale_edit,
            ),
        ]

    def on_dark_changed(self, e=None):
        mode = theme.DARK if self.dark_switch.value else theme.LIGHT
        RueckgratConfig().theme = mode
        theme.apply_theme(self.page, mode)
        self.on_mode_changed()

    def on_font_scale_changed(self, e=None):
        scale = float(self.font_scale_edit.value)
        RueckgratConfig().font_scale = scale
        theme.apply_theme(self.page, new_font_scale=scale)
        self.on_mode_changed()


class DocSettingsPage(ft.Column):
    """a markdown file from the project root, e.g. CREDITS.md (with {version}) or THIRD_PARTY_LICENSES.md"""
    def __init__(self, file_name: str):
        super().__init__(expand=True, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        text = _read_doc(file_name)
        if not text:
            self.controls = [ft.Text(f"{file_name} not found", color=theme.TEXT_DIM, size=12)]
            return
        self.controls = [
            ft.Markdown(
                value=text.replace("{version}", chat_version()),
                selectable=True,
                extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,   # includes tables
                on_tap_link=self._open_link,
                md_style_sheet=theme.MARKDOWN_STYLE,
            ),
        ]

    async def _open_link(self, e):
        if e.data:
            await ft.UrlLauncher().launch_url(e.data)


class SettingsPage(BasePage):
    def __init__(self, navigator):
        super().__init__(navigator)

        self.header = Header(navigator, False, True)
        self.header.on_go_back = self.on_go_back

        logged_in = bool(Hub.access_token)
        # before login only the hub connection can be set
        # the hub's file share once logged in (none: no section)
        self.pages = {"Network": NetworkSettingsPage(Hub.get_file_share() if logged_in else None)}
        if logged_in:
            self.pages = {
                "Profile": ProfileSettingsPage(self.navigator),
                "Account": AccountSettingsPage(self.navigator),
                "Preferences": PreferencesSettingsPage(self.navigator),
                **self.pages,
            }
        else:
            self.pages["Network"].on_ok = self.on_go_back
        # with or without login
        self.pages["Appearance"] = AppearanceSettingsPage(self.on_mode_changed)
        self.pages["Credits"] = DocSettingsPage("CREDITS.md")
        self.pages["Licenses"] = DocSettingsPage("THIRD_PARTY_LICENSES.md")
        tabs = list(self.pages)
        self.content_slot = ft.Container(content=self.pages[tabs[0]], expand=True)

        self.page_selector = RowSelector(tabs, True, 1)
        self.page_selector.on_selection_changed = self.on_page_changed
        self.page_selector.select(tabs[0])

        self.controls = [
            ft.Container(
                padding=20,
                expand=True,
                content=ft.Column(
                    expand=True,
                    controls=[
                        self.header,
                        ft.Row(
                            expand=True,
                            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                            controls=[
                                ft.Container(
                                    width=120,   # fits "Preferences"
                                    content=ft.Column(
                                        controls=[
                                            self.page_selector,
                                            ft.Container(expand=True),
                                        ]
                                    ),
                                ),
                                self.content_slot,
                            ],
                        ),
                    ],
                ),
            )
        ]

    def on_go_back(self, e=None):
        if not self.navigator.back():
            self.navigator("contacts" if Hub.access_token else "login")

    def on_enter(self, tab: str | None = None, **kwargs):
        if tab in self.pages:
            self.page_selector.select(tab)
            self.on_page_changed(tab)

    def on_mode_changed(self):
        # every page is built anew with the new colours, this one opens on the same tab again
        self.navigator("settings", tab="Appearance")

    def on_page_changed(self, page_name: str):
        self.content_slot.content = self.pages[page_name]
        self.content_slot.update() 