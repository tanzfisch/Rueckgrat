import flet as ft

from rueckgrat_client.ui import theme


class HubAddressView(ft.Container):
    """#273 the first start without a hub set (the installer sets it): its host name or IP address and port.
    on_save(host, port). the certificate is checked afterwards, like for every hub"""

    def __init__(self, host: str, port: str, on_save, **kwargs):
        self._on_save = on_save
        self._host = ft.TextField(label="Hub host or IP address", value=host, autofocus=True, width=theme.scaled(320))
        self._port = ft.TextField(label="Hub port", value=port, width=theme.scaled(320), on_submit=self._save)
        super().__init__(expand=True, alignment=ft.Alignment.CENTER, content=ft.Column(
            [ft.Text("Rückgrat surveillance", size=22), ft.Text("Where is your Rückgrat hub?"), self._host, self._port,
             ft.Button("Continue", on_click=self._save)],
            tight=True, spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER), **kwargs)

    async def _save(self, e):
        host, port = self._host.value.strip(), self._port.value.strip()
        if host and port.isdigit():
            await self._on_save(host, port)
