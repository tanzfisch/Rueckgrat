import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t

from app.ui import BasePage
from app.utils import Hub
from app.utils.config import RueckgratConfig
from app.ui.widgets import Header, SideMenu, CamerasPage


class CameraViewerPage(BasePage):
    """#273 the cameras tool: the user's cameras through the hub (the surveillance app's CamerasPage), to watch, listen
    and talk only. scanning and a camera's name and login stay in the surveillance app. the reload button is in the
    header (like the gallery's page buttons). leaving the page stops the players, the stills and talking (CamerasPage.close).
    a user without access (Hub.camera_access) gets a note instead of the cameras, the tool is not offered to them"""

    def __init__(self, navigator):
        super().__init__(navigator)
        self._allowed = Hub.camera_access()
        self._reload_btn = ft.IconButton(
            icon=ft.Icons.REFRESH,
            tooltip=t("cameras.reload"),
            width=theme.scaled(40),
            height=theme.scaled(40),
            style=theme.STYLES["icon_button"]["style"],
            visible=self._allowed,
            on_click=lambda e: self.reload(),
        )
        # #312 the priority cameras picked on this device, kept in its settings, chosen in the header's menu
        config = RueckgratConfig()
        self._cameras = CamerasPage(manage=False, priority_cameras=config.priority_cameras,
                                    on_priority_change=self._save_priority_cameras)
        # this device's software video rendering, kept in its settings
        self._cameras.set_software_video_rendering(config.software_video_rendering)
        self._header = Header(navigator, selected_contact=False, actions=[self._cameras.boxes_button(), self._cameras.priority_menu(), self._reload_btn])
        self._header.on_go_back = self.on_go_back
        shown = self._cameras if self._allowed else ft.Container(
            expand=True, alignment=ft.Alignment.CENTER,
            content=ft.Text(t("cameras.no_access"), color=theme.TEXT_DIM))
        # #249 the tools on the left of a very wide window
        self._side_menu = SideMenu(ft.Container(
            expand=True,
            margin=20,
            content=ft.Column(expand=True, controls=[self._header, shown]),
        ), build=lambda: self._header.tools_menu("cameras"), on_shown=lambda shown: self._header.show_tools_button(not shown))
        self.controls = [self._side_menu]

    @staticmethod
    def _save_priority_cameras(ids: list[int]):
        RueckgratConfig().priority_cameras = ids

    def cameras(self) -> CamerasPage:
        return self._cameras

    def reload_button(self) -> ft.IconButton:
        return self._reload_btn

    def reload(self):
        """the cameras from the hub again"""
        if self._allowed:
            self.page.run_task(self._cameras.reload)

    def on_go_back(self, e=None):
        self.navigator.back()

    def on_enter(self, **kwargs):
        self._side_menu.attach()

    def on_leave(self):
        self._side_menu.detach()
        self._cameras.close()
