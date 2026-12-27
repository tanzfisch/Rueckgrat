import copy
import json
import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t

from app.ui import BasePage
from app.ui.widgets import Header, VoiceSelector, ProfileImageSlot, MessageBox
from app.utils import Contact, Hub, Capabilities
from app.audio import Text_To_Speech
from rueckgrat_client.common import (
    get_logger, Utils, IMAGE_STYLE_OPTIONS, IMAGE_STYLE_ICONS, CHATTINESS_OPTIONS, 
    QUIET_HOUR_OPTIONS, PHOTO_OPTIONS, REACH_WINDOW_OPTIONS, SURVEILLANCE_EVENT_OPTIONS
)

logger = get_logger()

COMPANION_SECTION = "profile.section.companion"   # shown under the companion switch, only while it is on

PROFILE_SECTIONS = [
    (COMPANION_SECTION, [
        ("profile.field.chattiness", ["companion_settings", "chattiness"], "select"),
        ("profile.field.quiet_from", ["companion_settings", "quiet_from"], "select"),
        ("profile.field.quiet_until", ["companion_settings", "quiet_until"], "select"),
        ("profile.field.photos", ["companion_settings", "photos"], "select"),
        ("profile.field.reach_window", ["companion_settings", "reach_window"], "select"),
        ("profile.field.surveillance_events", ["companion_settings", "surveillance_events"], "select"),
    ]),
    ("profile.section.story", [
        ("profile.field.background", ["background_hook"], "text"),
        ("profile.field.relationship", ["relationship"], "text"),
        ("profile.field.body_language", ["body_language"], "text"),
        ("profile.field.style", ["style"], "text"),
    ]),
    ("profile.section.objectives", [
        ("profile.field.primary_objective", ["objectives", "primary"], "text"),
        ("profile.field.secondary_objectives", ["objectives", "secondary"], "list"),
    ]),
    ("profile.section.interaction", [
        ("profile.field.tone", ["interaction_style", "tone"], "text"),
        ("profile.field.engagement", ["interaction_style", "engagement"], "text"),
        ("profile.field.quirks", ["interaction_style", "quirks"], "list"),
    ]),
    ("profile.section.appearance", [
        ("profile.field.image_style", ["appearance", "image_style"], "select"),
        ("profile.field.general", ["appearance", "general"], "text"),
        ("profile.field.face", ["appearance", "face"], "text"),
        ("profile.field.hair", ["appearance", "hair"], "text"),
        ("profile.field.skin", ["appearance", "skin"], "text"),
        ("profile.field.upper_body", ["appearance", "upper_body"], "text"),
        ("profile.field.body", ["appearance", "body"], "text"),
    ]),
    ("profile.section.picture_setting", [
        ("profile.field.location", ["profile_picture_context", "location"], "text"),
        ("profile.field.topic", ["profile_picture_context", "topic"], "text"),
        ("profile.field.action", ["profile_picture_context", "assistant", "action"], "text"),
        ("profile.field.head", ["profile_picture_context", "assistant", "head"], "text"),
        ("profile.field.upper_clothing", ["profile_picture_context", "assistant", "upper_body"], "text"),
        ("profile.field.lower_clothing", ["profile_picture_context", "assistant", "body"], "text"),
    ]),
    ("profile.section.image_gen", [
        ("profile.field.seed", ["image_parameters", "seed"], "long"),
        ("profile.field.steps", ["image_parameters", "steps"], "long"),
        ("profile.field.cfg", ["image_parameters", "cfg"], "float"),
    ]),
]

# #253 the fields of one circumstance (its key is its own field): what it leaves empty stays global
CIRCUMSTANCE_FIELDS = [
    ("profile.field.when_applies", ["description"], "text"),
    ("profile.field.secondary_objectives", ["objectives", "secondary"], "list"),
    ("profile.field.tone", ["interaction_style", "tone"], "text"),
    ("profile.field.engagement", ["interaction_style", "engagement"], "text"),
    ("profile.field.quirks", ["interaction_style", "quirks"], "list"),
    ("profile.field.body_language", ["body_language"], "text"),
    ("profile.field.style", ["style"], "text"),
]

SELECT_I18N_PREFIX = {
    ("appearance", "image_style"): "style.",
    ("companion_settings", "chattiness"): "companion.chattiness.",
    ("companion_settings", "photos"): "companion.photos.",
    ("companion_settings", "reach_window"): "companion.reach_window.",
    ("companion_settings", "surveillance_events"): "companion.surveillance.",
}

SELECT_OPTIONS = {
    ("appearance", "image_style"): IMAGE_STYLE_OPTIONS,
    ("companion_settings", "chattiness"): CHATTINESS_OPTIONS,
    ("companion_settings", "quiet_from"): QUIET_HOUR_OPTIONS,
    ("companion_settings", "quiet_until"): QUIET_HOUR_OPTIONS,
    ("companion_settings", "photos"): PHOTO_OPTIONS,
    ("companion_settings", "reach_window"): REACH_WINDOW_OPTIONS,
    ("companion_settings", "surveillance_events"): SURVEILLANCE_EVENT_OPTIONS,
}

# #273 fields only users who may use the surveillance tool see (a hidden field keeps its value)
SURVEILLANCE_FIELDS = {("companion_settings", "surveillance_events")}

# optional images for "select" fields, keyed by key path: {stored value: image src shown in front of the option}
SELECT_ICONS = {
    ("appearance", "image_style"): IMAGE_STYLE_ICONS,
}


def _option_image(src: str | None) -> ft.Control | None:
    # small image in front of a dropdown option, None means no leading element.
    # a missing file shows an empty box of the same size, so the option texts stay aligned
    if not src:
        return None
    return ft.Image(src=src, width=32, height=32, fit=ft.BoxFit.COVER, border_radius=4,
                    error_content=ft.Container(width=32, height=32))


SELECT_MAX_VISIBLE = 8         # longer option lists (the 24 quiet hours) scroll in a menu of this many rows
SELECT_ROW_HEIGHT = 48


def _select_field(label: str, path: list[str]) -> ft.Dropdown:
    key_path = tuple(path)
    options = SELECT_OPTIONS[key_path]
    prefix = SELECT_I18N_PREFIX.get(key_path)
    return ft.Dropdown(
        label=label,
        menu_height=SELECT_MAX_VISIBLE * SELECT_ROW_HEIGHT if len(options) > SELECT_MAX_VISIBLE else None,
        options=[
            ft.DropdownOption(
                key=option,
                text=t(f"{prefix}{option}") if prefix else (f"{option.replace('_', ' ')}: {description}" if description else option.replace('_', ' ')),
                leading_icon=_option_image(SELECT_ICONS.get(key_path, {}).get(option)),
            )
            for option, description in options.items()
        ],
        expand=True,
        filled=True,
        fill_color=theme.SURFACE_FIELD,
    )


def _text_field(label: str, kind: str) -> ft.TextField:
    if kind == "long":
        return ft.TextField(
            label=label, 
            multiline=True, 
            min_lines=1, 
            max_lines=None,
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.NumbersOnlyInputFilter(),
        )
    elif kind == "float":
        return ft.TextField(
            label=label, 
            multiline=True, 
            min_lines=1, 
            max_lines=None,
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=ft.InputFilter(
                allow=True,
                regex_string=r"^[0-9]*\.?[0-9]*$",
                replacement_string="",
            ),
        )    
    else:
        return ft.TextField(label=label, multiline=True, min_lines=1, max_lines=None)


def _set_nested_value(data: dict, keys: list[str], value):
    for key in keys[:-1]:
        if not isinstance(data.get(key), dict):
            data[key] = {}
        data = data[key]
    data[keys[-1]] = value


def _fill_field(field, path: list[str], kind: str, data: dict):
    """a form field shows the value at path in data"""
    value = Utils.get_nested_value(data, path, "")
    if kind == "select":
        # unknown or missing values show as "nothing selected" instead of an invalid option
        field.value = value if value in SELECT_OPTIONS[tuple(path)] else None
        return
    if kind == "list":
        value = "\n".join(str(v) for v in value) if isinstance(value, list) else str(value or "")
    field.value = value if isinstance(value, str) else json.dumps(value)


def _field_value(field, kind: str):
    """what a form field holds, as stored"""
    text = field.value or ""
    if kind == "list":
        return [line.strip() for line in text.splitlines() if line.strip()]
    if kind == "long":
        return int(text)
    if kind == "float":
        return float(text)
    return text


class CircumstanceCard(ft.Container):
    """#253 one circumstance on the profile page: its key (name(), a flet control has a key of its own), the CIRCUMSTANCE_FIELDS, a delete button"""

    def __init__(self, key: str, circumstance: dict, on_delete):
        self._name = _text_field(t("profile.circumstance_name"), "text")
        self._name.value = key
        self._fields = [(path, kind, _text_field(t(label), kind)) for label, path, kind in CIRCUMSTANCE_FIELDS]
        for path, kind, field in self._fields:
            _fill_field(field, path, kind, circumstance)
        super().__init__(
            border=ft.Border.all(1, theme.TEXT), border_radius=8, padding=8,
            content=ft.Column(spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[    # #253 full-width fields, narrow ones wrap every few words
                ft.Row([ft.Container(content=self._name, expand=True),
                        ft.IconButton(icon=ft.Icons.DELETE, tooltip=t("profile.delete_circumstance"), on_click=lambda e: on_delete(self))]),
                *[field for _, _, field in self._fields],
            ]),
        )

    def name(self) -> str:
        return (self._name.value or "").strip()

    def circumstance(self) -> dict:
        """only the fields set, the empty ones stay global"""
        circumstance = {}
        for path, kind, field in self._fields:
            value = _field_value(field, kind)
            if value:
                _set_nested_value(circumstance, path, value)
        return circumstance


class ProfilePage(BasePage):
    def __init__(self, navigator):
        super().__init__(navigator)
        self.contact_id = None

        self.header = Header(navigator, False, True)
        self.header.on_go_back = self.on_go_back

        self.name = _text_field(t("wizard.contact.name"), "text")
        self.male_radio = ft.Radio(value="male", label=t("profile.male"))
        self.female_radio = ft.Radio(value="female", label=t("profile.female"))
        self.gender_group = ft.RadioGroup(
            value="male",
            content=ft.Row(controls=[self.male_radio, self.female_radio]),
        )
        self.role = _text_field(t("profile.role"), "text")
        self.personality = _text_field(t("profile.persona"), "text")
        self.voice_selector = VoiceSelector(Hub.get_predefined_voices(), on_play_sample=Text_To_Speech.play_voice_sample)
        self.companion_switch = ft.Switch(label=t("profile.companion_switch"), active_color=theme.ACCENT,
                                          on_change=lambda e: self._show_companion_settings())
        self.companion_loaded = False   # the hub's state, a different switch value is sent on save

        # original profile dict, so fields without a form entry survive a save
        self.profile_base = {}
        self.profile_fields = []  # (key path, kind, TextField)
        profile_controls, companion_controls = [], []
        for section, fields in PROFILE_SECTIONS:
            controls = companion_controls if section == COMPANION_SECTION else profile_controls
            controls.append(ft.Text(t(section), style=theme.STYLES["section_heading"]))
            for label, path, kind in fields:
                field = _select_field(t(label), path) if kind == "select" else _text_field(t(label), kind)
                field.visible = tuple(path) not in SURVEILLANCE_FIELDS or Hub.surveillance_allowed
                self.profile_fields.append((path, kind, field))
                controls.append(field)
        self.companion_settings = ft.Column(controls=companion_controls, spacing=12, visible=False)
        # #253 the circumstances: a card each, "add" makes an empty one
        self.circumstances = ft.Column(spacing=12)
        profile_controls += [
            ft.Text(t("profile.circumstances_heading"), style=theme.STYLES["section_heading"]),
            self.circumstances,
            ft.Button(t("profile.add_circumstance"), on_click=lambda e: self.add_circumstance(), style=theme.STYLES["button"]["style"]),
        ]
        # #338 per-contact Proton Mail account (auto-saves on blur/submit for existing contacts, no Save button)
        self.email_address = ft.TextField(
            label=t("profile.email_address"),
            on_blur=self._on_email_autosave,
            on_submit=self._on_email_autosave,
        )
        self.email_password = ft.TextField(
            label=t("profile.email_password"),
            password=True,
            can_reveal_password=True,
            on_blur=self._on_email_autosave,
            on_submit=self._on_email_autosave,
        )
        self.email_password_set = False
        self.email_allowed_senders = ft.TextField(
            label=t("profile.email_allowed_senders"),
            hint_text=t("profile.email_allowed_senders_hint"),
            multiline=True,
            min_lines=1,
            max_lines=3,
            on_blur=self._on_email_autosave,
            on_submit=self._on_email_autosave,
        )
        self.email_status = ft.Text("", size=12, color=theme.TEXT_MUTED)
        self.email_test_btn = ft.Button(
            t("profile.email_test"),
            on_click=self._on_email_test,
            style=theme.STYLES["button"]["style"],
            visible=False,
        )
        profile_controls += [
            ft.Text(t("profile.email_heading"), style=theme.STYLES["section_heading"]),
            self.email_address,
            self.email_password,
            self.email_allowed_senders,
            self.email_test_btn,
            self.email_status,
        ]
        self.file_picker = ft.FilePicker()

        # the contact's current profile image, a tap on it or on the pen changes it. hidden for a new contact
        self.profile_image = ProfileImageSlot(
            title=t("profile.contact_image"),
            on_upload=lambda data: Hub.upload_contact_image(self.contact_id, data),
            on_pick=lambda file_key: Hub.pick_contact_image(self.contact_id, file_key),
            visible=False,
        )

        self.controls = [
            
            ft.Container(
                expand=True,
                margin=20,
                content=ft.Column(
                    expand=True,
                    controls=[
                        self.header,
                        ft.ListView(
                            expand=True,
                            spacing=12,
                            padding=12,
                            controls=[
                                self.profile_image,
                                self.name,
                                ft.Row(
                                    tight=True,
                                    controls=[
                                        ft.Text(t("wizard.contact.gender")),
                                        self.gender_group,
                                    ]
                                ),
                                self.companion_switch,
                                self.companion_settings,
                                Capabilities.bind(ft.Row(     # only while the hub can speak
                                    controls=[
                                        ft.Text(t("wizard.contact.voice")),
                                        ft.Container(content=self.voice_selector, expand=True),
                                    ]
                                ), "tts"),
                                self.role,
                                self.personality,
                                *profile_controls,
                            ],
                        ),
                        ft.Column(
                            tight=True,
                            controls=[
                                ft.Button(t("common.load"), width=float("inf"), on_click=self._on_load, style=theme.STYLES["button"]["style"]),
                                ft.Button(t("common.export"), width=float("inf"), on_click=self._on_export, style=theme.STYLES["button"]["style"]),
                                ft.Row(
                                    controls=[
                                        ft.Button(t("common.cancel"), expand=True, on_click=self._on_cancel, style=theme.STYLES["button"]["style"]),
                                        ft.Button(t("profile.save_profile"), expand=True, on_click=self._on_save, style=theme.STYLES["button"]["style"]),
                                    ]
                                ),
                            ],
                        ),
                    ],
                ),
            ),
        ]

    def did_mount(self):
        if self.file_picker not in self.page.services:
            self.page.services.append(self.file_picker)

    def on_go_back(self, e=None):
        self.navigator.back()

    def clear_form(self):
        self.name.value = ""
        self.role.value = ""
        self.personality.value = ""
        self.profile_base = {}
        for _, kind, field in self.profile_fields:
            field.value = None if kind == "select" else ""
        self.circumstances.controls.clear()
        self.set_gender("male")
        self.voice_selector.set_current_voice("")
        self.profile_image.visible = False
        self.companion_switch.value = self.companion_loaded = False
        self.companion_settings.visible = False
        self.email_address.value = ""
        self.email_password.value = ""
        self.email_password.hint_text = ""
        self.email_password_set = False
        self.email_allowed_senders.value = ""
        self.email_status.value = ""
        self.email_test_btn.visible = False
        self.update()

    def fill_form(self, contact):
        self.name.value = Utils.get_nested_value(contact, ["identity", "name"], "")
        self.set_gender(Utils.get_nested_value(contact, ["identity", "gender"], ""))
        self.role.value = Utils.get_nested_value(contact, ["identity", "role"], "")
        self.personality.value = Utils.get_nested_value(contact, ["identity", "personality"], "")
        profile = Utils.get_nested_value(contact, ["profile"], {}) or {}
        self.profile_base = copy.deepcopy(profile)
        for path, kind, field in self.profile_fields:
            _fill_field(field, path, kind, profile)
        circumstances = profile.get("circumstances")
        self.circumstances.controls = [CircumstanceCard(key, circumstance, self.remove_circumstance)
                                       for key, circumstance in (circumstances if isinstance(circumstances, dict) else {}).items()
                                       if isinstance(circumstance, dict)]
        voice_id = Utils.get_nested_value(profile, ["tts_parameters", "voice_id"], "")
        # fetch again, the user may have stored more predefined voices since the selector was built
        self.voice_selector.set_current_voice(voice_id, Hub.get_predefined_voices() if voice_id else None)
        self.update()

    def load_profile(self):
        self.clear_form()
        if self.contact_id == -1:
            return
        contact = Hub.get_contact(self.contact_id)
        self.fill_form(contact)
        # only the hub sets the flag (PUT /contacts/{id}/companion), so it is read here and not in fill_form: _on_load only sets the switch
        self.companion_loaded = bool(Utils.get_nested_value(contact, ["profile", "companion"], False))
        self.companion_switch.value = self.companion_loaded
        self.companion_switch.update()
        self._show_companion_settings()
        self.profile_image.visible = True
        self.profile_image.show(Contact(contact or {}).get_latest_profile_image_name())
        self._load_contact_email()


    def _load_contact_email(self):
        if self.contact_id is None or self.contact_id == -1:
            return
        info = Hub.get_contact_email(self.contact_id) or {}
        self.email_address.value = info.get("address") or ""
        self.email_password.value = ""
        self.email_password_set = bool(info.get("password_set"))
        self.email_password.hint_text = t("profile.email_password_saved") if self.email_password_set else ""
        self.email_allowed_senders.value = info.get("allowed_senders") or ""
        self.email_test_btn.visible = bool(self.email_address.value and self.email_password_set)
        self.email_status.value = ""
        self.update()

    def _persist_contact_email(self, silent: bool = False):
        if self.contact_id is None or self.contact_id == -1:
            return
        addr = (self.email_address.value or "").strip()
        pwd = self.email_password.value or ""
        allowed = (self.email_allowed_senders.value or "").strip()
        if not addr and not pwd and not self.email_password_set and not allowed:
            return
        payload = {"address": addr, "allowed_senders": allowed}
        if pwd:
            payload["password"] = pwd
        saved = Hub.set_contact_email(self.contact_id, payload)
        if saved is None:
            if not silent:
                self.email_status.value = t("profile.email_save_failed")
                self.update()
            return
        self.email_password.value = ""
        self.email_password_set = bool(saved.get("password_set"))
        self.email_password.hint_text = t("profile.email_password_saved") if self.email_password_set else ""
        self.email_allowed_senders.value = saved.get("allowed_senders") or ""
        self.email_test_btn.visible = bool((saved.get("address") or "") and self.email_password_set)
        if not silent:
            self.email_status.value = t("profile.email_saved")
            self.update()

    def _on_email_autosave(self, e=None):
        """#338 auto-saves per-contact Proton Mail credentials on blur/submit without a Save button"""
        if self.contact_id is None or self.contact_id == -1:
            return
        self._persist_contact_email(silent=False)

    def _on_email_test(self, e=None):
        if self.contact_id is None or self.contact_id == -1:
            return
        self.email_status.value = t("profile.email_checking")
        self.update()
        res = Hub.test_contact_email(self.contact_id)
        if res.get("ok"):
            self.email_status.value = t(
                "profile.email_connected",
                address=res.get("address", ""),
                messages=res.get("messages", 0),
                unread=res.get("unread", 0),
            )
        else:
            self.email_status.value = t("profile.email_not_connected", error=res.get("error", ""))
        self.update()

    def _show_companion_settings(self):
        """the companion settings only while the switch is on. hidden fields keep their values, they are saved either way"""
        self.companion_settings.visible = bool(self.companion_switch.value)
        self.companion_settings.update()

    async def _on_load(self, e=None):
        files = await self.file_picker.pick_files(dialog_title="Import Profile")
        if not files or not files[0].path:
            return
        with open(files[0].path, "r") as file:
            data = json.load(file)
        companion = Utils.get_nested_value(data, ["profile", "companion_settings", "companion"], False)
        self.fill_form(data)
        # only the switch, Save sends a changed value through PUT /contacts/{id}/companion
        self.companion_switch.value = companion
        self.companion_switch.update()
        self._show_companion_settings()

    async def _on_export(self, e=None):
        path = await self.file_picker.save_file(dialog_title="Export Profile")
        if not path:
            return
        data = self.get_data()
        voice = self.voice_selector.get_voice()
        if voice and "predefined_id" in voice:
            # the voices.json id instead of the uuid, the uuid differs between hubs. the hub resolves it on import
            _set_nested_value(data["profile"], ["tts_parameters", "voice_id"], voice["predefined_id"])
        data.setdefault("profile", {}).setdefault("companion_settings", {})["companion"] = bool(self.companion_switch.value)
        with open(path, "w") as file:
            json.dump(data, file, indent=4)

    def _on_cancel(self, e=None):
        self.navigator.back()

    def _on_save(self, e=None):
        """switching the companion off drops its calendar with the user's open tasks (#170): asks first when it has some"""
        if self.contact_id != -1 and self.companion_loaded and not self.companion_switch.value:
            tasks = Hub.get_contact_tasks(self.contact_id) or []
            if tasks:
                listed = "\n".join(f"- {task['task']}" for task in tasks[:5]) + ("\n- ..." if len(tasks) > 5 else "")
                MessageBox.confirm(self.page, f"Switching the companion off deletes its {len(tasks)} open task(s):\n{listed}",
                                   self._save, title=t("profile.companion_off_title"), ok_text=t("profile.companion_off_ok"))
                return
        self._save()

    def _save(self):
        if self.contact_id == -1:
            self.contact_id = Hub.create_contact()
        data = self.get_data()
        _set_nested_value(data["profile"], ["tts_parameters", "voice_id"], self._resolve_voice_id())
        Hub.update_contact(self.contact_id, data)
        self._persist_contact_email(silent=True)

        enabled = bool(self.companion_switch.value)
        if enabled != self.companion_loaded:
            if not Hub.set_contact_companion(self.contact_id, enabled):
                self.page.show_dialog(ft.SnackBar(ft.Text("The companion could not be switched " + ("on" if enabled else "off"))))
                return
            self.companion_loaded = enabled
        self.navigator.back()

    def _resolve_voice_id(self) -> str:
        # "" means the default voice. if the hub call fails keep the voice the contact had instead of wiping it
        voice = self.voice_selector.get_voice()
        if voice is None:
            return ""
        voice_id = Hub.voice_of(voice, self.gender_group.value or "")
        if not voice_id:
            logger.error("storing the voice failed, keeping the current voice")
            return self.voice_selector.current_voice_id
        return voice_id

    def on_enter(self, **kwargs):
        self.contact_id = kwargs.get("contact_id")
        self.load_profile()

    def on_leave(self):
        pass

    def add_circumstance(self):
        self.circumstances.controls.append(CircumstanceCard("", {}, self.remove_circumstance))
        self.update()

    def remove_circumstance(self, card: CircumstanceCard):
        self.circumstances.controls.remove(card)
        self.update()

    def set_gender(self, gender: str):
        if not gender:
            return
        self.gender_group.value = gender.lower()
        self.profile_image.set_gender(self.gender_group.value)

    def get_data(self):
        gender = self.gender_group.value or "male"
        profile = copy.deepcopy(self.profile_base)
        profile.pop("companion", None)
        for path, kind, field in self.profile_fields:
            _set_nested_value(profile, path, _field_value(field, kind))
        # #253 the cards replace the loaded circumstances (a deleted one goes), none: no key, like before
        profile.pop("circumstances", None)
        circumstances = {card.name(): card.circumstance() for card in self.circumstances.controls if card.name()}
        if circumstances:
            profile["circumstances"] = circumstances
        return {
            "identity": {
                "name": self.name.value or "",
                "gender": gender,
                "role": self.role.value or "",
                "personality": self.personality.value or "",
            },
            "profile": profile,
        }