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
        # optional, the hub only checks the format
        self.email_edit = ft.TextField(label="Email (optional)", value=Hub.get_email(), **theme.STYLES["field"])
        self.current_pass_edit = ft.TextField(label="Current password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.new_pass_edit = ft.TextField(label="New password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.confirm_pass_edit = ft.TextField(label="Confirm new password", password=True, can_reveal_password=True, **theme.STYLES["field"])
        self.controls = [
            SettingsSection(
                "User name",
                ft.Text(Hub.get_user_name() or "unknown", weight=ft.FontWeight.BOLD),   # the login name, can't be changed
            ),
            SettingsSection(
                "Email",
                self.email_edit,
                ft.Button("save email", on_click=self.on_click_save_email, style=theme.STYLES["button"]["style"]),
            ),
            SettingsSection(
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
            ], spacing=theme.scaled(20), horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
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
        self._on_logged_out()

