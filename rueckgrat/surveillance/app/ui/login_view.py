import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.common import Debounce
from rueckgrat_client.common.i18n import t


class LoginView(ft.Container):
    """#273 name and password for the hub. login(name, password) gives None or the message to show. message: shown from
    the start (why the user is back here)"""

    def __init__(self, login, message: str = "", **kwargs):
        self._login = login
        submit = Debounce(self._submit)     # #282 a fast double click or enter logs in once
        self._name = ft.TextField(label=t("auth.name"), autofocus=True, width=theme.scaled(320), on_submit=submit)
        self._password = ft.TextField(label=t("auth.password"), password=True, can_reveal_password=True, width=theme.scaled(320),
                                      on_submit=submit)
        self._error = ft.Text(message, color=ft.Colors.ERROR, visible=bool(message))
        super().__init__(expand=True, alignment=ft.Alignment.CENTER, content=ft.Column(
            [ft.Text(t("auth.surveillance_title"), size=22), self._name, self._password, self._error,
             ft.Button(t("auth.login"), on_click=submit)],
            tight=True, spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER), **kwargs)

    async def _submit(self):
        message = await self._login(self._name.value.strip(), self._password.value)
        self._password.value = ""
        self._error.value = message or ""
        self._error.visible = bool(message)
        self.update()
