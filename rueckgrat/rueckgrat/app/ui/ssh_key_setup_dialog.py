"""#311 dialog that asks for the ssh login password to install the ssh key on a discovered machine."""

import asyncio
from typing import Awaitable, Callable

import flet as ft

from rueckgrat_client.ui.app_dialog import AppDialog

from app.model.ssh_key_setup import SshKeySetup


class SshKeySetupDialog(AppDialog):
    """Asks for the password of user@addr once, installs the ssh key, and shows the result.

    The password stays in the masked field until the installation starts, then the field is cleared. It is not stored
    anywhere. On a wrong password the dialog stays open for another try.
    """

    def __init__(
        self,
        setup: SshKeySetup,
        user: str,
        addr: str,
        on_finished: Callable[[str, str], Awaitable[None]],
    ):
        self._setup = setup
        self._user = user
        self._addr = addr
        self._on_finished = on_finished
        self._running = False
        self._password_field = ft.TextField(
            label=f"Password of {user}@{addr}",
            password=True,
            can_reveal_password=True,
            autofocus=True,
            on_submit=self._install_clicked,
        )
        self._status = ft.Text("", size=12, color=ft.Colors.GREY_500)
        self._progress = ft.ProgressRing(width=16, height=16, stroke_width=2, visible=False)
        self._install_button = ft.FilledButton("Install key", icon=ft.Icons.KEY_OUTLINED, on_click=self._install_clicked)
        self._cancel_button = ft.TextButton("Cancel", on_click=self._cancel_clicked)
        note = "If there is no ssh key on this computer yet, ~/.ssh/id_ed25519 is created without a passphrase."
        if setup.has_local_key():
            note = "Your existing ssh key on this computer will be installed on that machine."
        super().__init__(
            modal=True,
            title=ft.Text(f"Set up SSH key on {addr}"),
            content=ft.Column(
                [
                    ft.Text(
                        f"Installs your ssh key for {user} on {addr}, so discovery can log in there with the key. "
                        "The password is used only for this and is not saved."
                    ),
                    self._password_field,
                    ft.Text(note, size=12, color=ft.Colors.GREY_500),
                    ft.Row([self._progress, self._status], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ],
                tight=True,
                spacing=10,
            ),
            actions=[self._cancel_button, self._install_button],
        )

    def _update(self) -> None:
        try:
            self.update()
        except RuntimeError:
            pass

    def _clear_password(self) -> str:
        password = self._password_field.value or ""
        self._password_field.value = ""
        return password

    async def _cancel_clicked(self, _e=None) -> None:
        if self._running:
            return
        self._clear_password()
        self.open = False
        self._update()

    async def _install_clicked(self, _e=None) -> None:
        if self._running:
            return
        password = self._clear_password()
        if not password:
            self._status.value = "Enter the password."
            self._status.color = ft.Colors.RED_400
            self._update()
            return
        self._running = True
        self._install_button.disabled = True
        self._cancel_button.disabled = True
        self._progress.visible = True
        self._status.value = "Installing the ssh key..."
        self._status.color = ft.Colors.GREY_500
        self._update()

        result, message = await asyncio.to_thread(self._setup.install_key, self._user, self._addr, password)
        password = ""
        self._running = False
        self._progress.visible = False

        if result in (SshKeySetup.OK, SshKeySetup.HOST_KEY_CHANGED):
            self.open = False
            self._update()
            await self._on_finished(result, message)
            return

        # wrong password or another failure: stay open for another try
        self._install_button.disabled = False
        self._cancel_button.disabled = False
        self._status.value = message
        self._status.color = ft.Colors.RED_400
        self._update()
        await self._on_finished(result, message)
