import json
import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t

from app.utils import Hub
from app.ui.wizzard_base import WizardPage, wizard_row
from app.ui.widgets import RowSelector, MessageBox, ProfileImageSlot
from app.ui.settings_page import timezone_options


class UserProfileForm(ft.Column):
    """the user's own character: name, gender, age, hair, eyes, ethnicity, body type and backstory"""


    def __init__(self, profile: dict = None, image_key: str | None = None):
        super().__init__(expand=True, spacing=14, scroll=ft.ScrollMode.AUTO)

        self.profile_image = ProfileImageSlot(
            title=t("wizard.user.profile_image"),
            file_key=image_key,
            on_upload=Hub.upload_user_image,
            on_pick=Hub.pick_user_image,
            on_remove=Hub.remove_user_image,
            gender=(profile or {}).get("gender"),
        )

        self.name_input = ft.TextField(
            value=((profile or {}).get("name") or "").strip(),
            hint_text=t("wizard.user.name_hint"),
            on_change=self.on_name_changed,
            filled=True,
            bgcolor=theme.SURFACE_FIELD,
            border=theme.field_border(22, theme.ACCENT),
            content_padding=ft.Padding.only(left=16, right=16, top=10, bottom=10),
            height=44,
        )

        self.gender = RowSelector({"male": theme.icon("male"), "female": theme.icon("female")})
        self.gender.select(profile["gender"] if profile else "male")

        self.backstory = ft.TextField(
            hint_text=t("wizard.user.backstory_hint"),
            multiline=True,
            min_lines=4,
            max_lines=8,
            value=profile["backstory"] if profile else "",
            filled=True,
            bgcolor=theme.SURFACE_FIELD,
            border=theme.field_border(16, theme.ACCENT),
            content_padding=16,
        )

        self.controls = [
            self.profile_image,
            wizard_row(t("wizard.contact.name"), self.name_input),
            wizard_row(t("wizard.contact.gender"), self.gender),
            wizard_row(t("wizard.contact.backstory"), self.backstory),
        ]

    def on_name_changed(self, e=None):
        if self.name_input.error:
            self.name_input.error = None
            self.name_input.update()

    def validate_name(self) -> bool:
        if (self.name_input.value or "").strip():
            return True
        self.name_input.error = t("wizard.user.name_required")
        self.name_input.update()
        return False

    def get_values(self):
        return {
            "name": (self.name_input.value or "").strip(),
            "gender": self.gender.get_selected(),
            "backstory": self.backstory.value or "",
        }


class WhereForm(ft.Column):
    """time zone (the companions plan their day in it) and the optional email, both kept on the hub"""

    def __init__(self):
        super().__init__(expand=True, spacing=14, scroll=ft.ScrollMode.AUTO)
        timezone = Hub.get_timezone()   # the hub answers its default if none is set, "" if it can't be reached
        self._timezone_shown = timezone or None     # saved only when the user picks another one: else it follows the device
        self.timezone = ft.Dropdown(
            value=timezone or None,
            options=timezone_options(timezone),
            expand=True,
            filled=True,
            fill_color=theme.SURFACE_FIELD,
            menu_height=400,
        )
        self.email_input = ft.TextField(
            value=Hub.get_email(),
            hint_text=t("common.optional"),
            on_change=self.on_email_changed,
            filled=True,
            bgcolor=theme.SURFACE_FIELD,
            border=theme.field_border(22, theme.ACCENT),
            content_padding=ft.Padding.only(left=16, right=16, top=10, bottom=10),
            height=44,
        )
        self.controls = [
            wizard_row(t("wizard.user.timezone"), self.timezone),
            wizard_row(t("settings.account.email"), self.email_input),
        ]

    def get_changed_timezone(self) -> str | None:
        """the timezone the user picked, None if they kept the one shown (the device's or their earlier choice)"""
        value = self.timezone.value or None
        return value if value != self._timezone_shown else None

    def on_email_changed(self, e=None):
        if self.email_input.error:
            self.email_input.error = None
            self.email_input.update()

    def validate_email(self) -> bool:
        # only a light check, the hub checks the format again. empty is fine, the email is optional
        email = (self.email_input.value or "").strip()
        if not email or ("@" in email and "." in email.rsplit("@", 1)[1]):
            return True
        self.email_input.error = t("wizard.user.email_invalid")
        self.email_input.update()
        return False


class UserProfileWizard(WizardPage):
    """the user's own profile. first_setup=True right after the first login: time zone and email first, then the profile"""

    show_cancel = True

    def __init__(self, navigator):
        super().__init__(navigator)
        self.first_setup = False
        self.where = None

    def _leave(self):
        if self.first_setup or not self.navigator.back():
            self.navigator("contacts")

    def _on_where_page(self) -> bool:
        return self.where is not None and self.content_slot.content is self.where

    def on_go_back(self, e=None):
        # the header's back: from the profile back to the time zone page, otherwise out
        if self.first_setup and not self._on_where_page():
            self._show_where()
            return
        self._leave()

    def on_cancel(self, e=None):
        # Skip on the time zone page goes on to the profile without saving, Skip or Cancel on the profile leaves
        if self._on_where_page():
            self._show_profile()
            return
        self._leave()

    def on_submit(self, e=None):
        if self._on_where_page():
            self._save_where()
            return
        if not self.form.validate_name():
            return
        Hub.update_user_data({"profile": json.dumps(self.form.get_values())})
        self._leave()

    def _save_where(self):
        if not self.where.validate_email():
            return
        email = (self.where.email_input.value or "").strip()
        timezone = self.where.get_changed_timezone()
        error = Hub.set_timezone(timezone) if timezone else None
        if not error and email:
            error = Hub.set_email(email)
        if error:
            MessageBox.error(self.page, error, title=t("common.not_saved"))
            return
        self._show_profile()

    def _show_where(self):
        self.cancel_btn.content = t("common.skip")
        self._show(self.where, t("common.next"), t("wizard.user.settings_title"), "")

    def _show_profile(self):
        self.cancel_btn.content = t("common.skip") if self.first_setup else t("common.cancel")
        self._show(self.form, t("common.save"), t("wizard.user.about_title"), t("wizard.user.about_subtitle"))

    def on_enter(self, **kwargs):
        self.first_setup = kwargs.get("first_setup", False)
        data = Hub.get_user_data() or {}
        self.form = UserProfileForm(profile=data.get("profile"), image_key=data.get("profile_image_key"))
        if self.first_setup:
            self.where = WhereForm()
            self._show_where()
        else:
            self._show_profile()
