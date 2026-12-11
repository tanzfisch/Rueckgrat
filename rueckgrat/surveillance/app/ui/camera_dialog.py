import flet as ft


class CameraDialog(ft.AlertDialog):
    """#273 a camera's name and login. the password is never shown: left empty it stays as it is.
    on_save(label, username, password) (None: unchanged), on_resolve(), on_delete()"""

    def __init__(self, camera: dict, on_save, on_resolve, on_delete):
        self._on_save, self._on_resolve, self._on_delete = on_save, on_resolve, on_delete
        self._label = ft.TextField(label="Name", value=camera.get("label") or camera.get("name", ""), max_length=100)
        self._username = ft.TextField(label="Camera user", max_length=200,
                                      hint_text="unchanged" if camera.get("has_login") else "")
        self._password = ft.TextField(label="Camera password", password=True, max_length=200,
                                      hint_text="unchanged" if camera.get("has_login") else "")
        details = " ".join(part for part in (camera.get("vendor"), camera.get("model")) if part)
        super().__init__(
            modal=True,
            title=ft.Text(camera.get("name", "Camera")),
            content=ft.Column([ft.Text(details or camera.get("host", ""), size=12), ft.Text(camera.get("status", ""), size=12),
                               self._label, self._username, self._password], tight=True, width=360),
            actions=[
                ft.TextButton("Delete", on_click=self._delete),
                ft.TextButton("Find streams", on_click=self._resolve),
                ft.TextButton("Cancel", on_click=lambda e: self._close()),
                ft.Button("Save", on_click=self._save),
            ],
        )

    def changes(self) -> dict:
        """what the user changed: label always, the login only when typed"""
        changes = {"label": self._label.value.strip()}
        if self._username.value or self._password.value:
            changes.update(username=self._username.value, password=self._password.value)
        return changes

    def _close(self):
        self.open = False
        self.update()

    async def _save(self, e):
        self._close()
        await self._on_save(self.changes())

    async def _resolve(self, e):
        self._close()
        await self._on_resolve()

    async def _delete(self, e):
        self._close()
        await self._on_delete()
