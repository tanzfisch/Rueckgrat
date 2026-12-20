"""#286 the Account settings of chat and the surveillance app: user name, email, password, logout"""
import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.message_box import MessageBox
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.utils.hub import Hub


class AccountSettingsPage(ft.Column):
    """login and the details the hub keeps: email, password, logout"""
    def __init__(self, on_logged_out):
        """on_logged_out(): after the logout, the app shows its login"""
        # scrolls, so small screens can reach every section. STRETCH gives fields and buttons the same width
        super().__init__(expand=True, spacing=theme.scaled(28), scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._on_logged_out = on_logged_out
        self._saved_email = Hub.get_email() or ""
        # optional, the hub only checks the format
        self.email_edit = ft.TextField(label="Email (optional)", value=self._saved_email, **theme.STYLES["field"])
        self.current_pass_edit = ft.TextField(label="Current password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.new_pass_edit = ft.TextField(label="New password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.confirm_pass_edit = ft.TextField(label="Confirm new password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.save_button = ft.Button("Save", on_click=self.on_click_save, style=theme.STYLES["button"]["style"])
        self.controls = [
            SettingsSection(
                "User name",
                ft.Text(Hub.get_user_name() or "unknown", weight=ft.FontWeight.BOLD),   # the login name, can't be changed
            ),
            SettingsSection(
                "Email",
                self.email_edit,
            ),
            SettingsSection(
                "Password",
                self.current_pass_edit,
                self.new_pass_edit,
                self.confirm_pass_edit,
            ),
            self.save_button,
            # the session action, kept apart from the account settings
            ft.Column([
                ft.Divider(color=theme.SURFACE_3),
                ft.Button("logout", on_click=self.on_click_logout, style=theme.STYLES["button"]["style"]),
            ], spacing=theme.scaled(20), horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
        ]

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _password_fields(self) -> tuple[ft.TextField, ft.TextField, ft.TextField]:
        return (self.current_pass_edit, self.new_pass_edit, self.confirm_pass_edit)

    def _has_password_input(self) -> bool:
        return any((edit.value or "") for edit in self._password_fields())

    def has_unsaved_changes(self) -> bool:
        return (self.email_edit.value or "") != self._saved_email or self._has_password_input()

    def discard_changes(self) -> None:
        self.email_edit.value = self._saved_email
        for edit in self._password_fields():
            edit.value = ""
        if self._current_page() is not None:
            self.update()

    def save(self) -> bool:
        email = self.email_edit.value or ""
        email_changed = email != self._saved_email
        current_pass = self.current_pass_edit.value or ""
        new_pass = self.new_pass_edit.value or ""
        confirm_pass = self.confirm_pass_edit.value or ""
        password_filled = bool(current_pass or new_pass or confirm_pass)

        if not email_changed and not password_filled:
            return True

        page = self._current_page()
        if password_filled:
            if new_pass != confirm_pass:
                MessageBox.error(page, "the new passwords do not match", title="Password not changed")
                return False
            if not current_pass or not new_pass:
                MessageBox.error(page, "please enter your current password and a new password", title="Password not changed")
                return False

        if email_changed:
            error = Hub.set_email(email)
            if error:
                MessageBox.error(page, error, title="Email not saved")
                return False
            self._saved_email = email

        if password_filled:
            error = Hub.change_password(current_pass, new_pass)
            if error:
                MessageBox.error(page, error, title="Password not changed")
                return False
            for edit in self._password_fields():
                edit.value = ""
            if page is not None:
                self.update()

        if email_changed and password_filled:
            MessageBox.show(page, "your email and password have been saved", title="Account saved")
        elif email_changed:
            MessageBox.show(page, "your email has been saved", title="Email saved")
        else:
            MessageBox.show(page, "your password has been changed", title="Password changed")
        return True

    def on_click_save(self, e=None):
        self.save()

    def on_click_logout(self, e=None):
        self.page.run_task(self._logout)

    async def _logout(self):
        await Hub.logout()
        self._on_logged_out()
