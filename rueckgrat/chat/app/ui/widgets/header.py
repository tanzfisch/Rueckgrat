import flet as ft
from rueckgrat_client.ui.app_dialog import AppDialog
from app.ui import theme
from rueckgrat_client.common.i18n import t
from app.utils import Contact, Hub, Paths, Capabilities, Backroom

# the app level views, in the order of the tools grid: (route, icon, label, the capabilities it needs to be offered)
TOOLS = [
    ("translate", ft.Icons.TRANSLATE, "translate", ()),     # typing works with the llm alone, its mic and speech hide on their own
    ("contacts", ft.Icons.CHAT, "characters", ()),
    ("image", ft.Icons.IMAGE, "image generation", ("image",)),
    ("gallery", ft.Icons.PHOTO_LIBRARY, "gallery", ()),
    ("transcribe", ft.Icons.TRANSCRIBE, "transcribe", ()),   # the saved transcripts work without stt, its record button shows it
    ("backroom", ft.Icons.DOOR_BACK_DOOR, "backroom", ()),    # #215 the agent jobs, passes and #170 tasks of all contacts
    ("notes", ft.Icons.STICKY_NOTE_2_OUTLINED, "notes", ()),    # #289 the notes, lists and bookmarks of all contacts
    ("cameras", ft.Icons.VIDEOCAM, "cameras", ()),     # #273 watch, listen and talk; the page says when the hub has no camera relay
]
CAMERAS = "cameras"       # #273 offered only to users who may use the cameras (Hub.camera_access)
BACKROOM = "backroom"   # its tile and the tools button show how many jobs and passes run (Backroom.running_count)


class Header(ft.Row):
    def __init__(
        self,
        navigator,
        selected_contact: bool = True,
        back_button: bool = True,
        on_go_back=None,
        on_open_profile=None,
        actions: list | None = None,
        **kwargs,
    ):
        """actions: the page's own buttons, right aligned in front of the app tools and the menu"""
        self.navigator = navigator
        self.on_go_back = on_go_back
        self.on_open_profile = on_open_profile
        self.contact = None

        self.back_btn = ft.IconButton(
            icon=ft.Image(
                src=theme.icon("back"),
                width=theme.scaled(24),
                height=theme.scaled(24),
                fit=ft.BoxFit.CONTAIN,
            ),
            width=theme.scaled(40),
            height=theme.scaled(40),
            on_click=self.handle_go_back,
            style=theme.STYLES["icon_button"]["style"],
        )

        self.profile_label = ft.Image(
            src=theme.profile_placeholder(None),
            width=theme.scaled(40),
            height=theme.scaled(40),
            fit=ft.BoxFit.COVER,
        )

        # a long name, a narrow screen or large text: the name gives way (ellipsis), the buttons at the right stay on screen
        self.contact_name = ft.Text("...", expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

        self.menu_btn = ft.IconButton(
            icon=ft.Image(
                src=theme.icon("menu"),
                width=theme.scaled(24),
                height=theme.scaled(24),
                fit=ft.BoxFit.CONTAIN,
            ),
            width=theme.scaled(40),
            height=theme.scaled(40),
            on_click=self.handle_open_menu,
            style=theme.STYLES["icon_button"]["style"],
        )

        controls = []
        if back_button:
            controls.append(self.back_btn)
        if selected_contact:
            # takes the room between the back button and the buttons at the right, the name ends in an ellipsis if needed
            controls.append(
                ft.GestureDetector(
                    content=ft.Row(
                        [self.profile_label, self.contact_name],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    on_tap=self._open_profile,
                    expand=True,
                )
            )
        else:
            controls.append(ft.Container(expand=True))
        if actions:
            # the page's buttons scroll sideways when they and the other buttons are wider than the screen (the transcribe
            # page has up to six), so the tools and menu buttons stay on screen. loose: only as wide as its buttons
            controls.append(ft.Row(list(actions), spacing=kwargs.get("spacing", 10), scroll=ft.ScrollMode.AUTO, expand=True, expand_loose=True, alignment=ft.MainAxisAlignment.END))

        self._tools_btn = None
        if Hub.access_token:
            self._tools_btn = self._tools_menu()
            controls.append(self._tools_btn)
        controls.append(self.menu_btn)

        super().__init__(
            controls=controls,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            **kwargs,
        )

    def _tools_menu(self) -> ft.IconButton:
        return ft.IconButton(
            icon=ft.Icons.APPS,
            tooltip=t("common.tools"),
            width=theme.scaled(40),
            height=theme.scaled(40),
            style=theme.STYLES["icon_button"]["style"],
            on_click=self._open_tools,
            badge=self._running_badge(),
        )

    @staticmethod
    def _running_badge() -> ft.Badge | None:
        """#215 the number of running jobs and passes, None while none runs"""
        running = Backroom.running_count()
        return ft.Badge(label=str(running), bgcolor=theme.ACCENT, text_color=theme.ON_ACCENT) if running else None

    def did_mount(self):
        if self._tools_btn is not None:
            Backroom.add_listener(self._on_jobs)

    def will_unmount(self):
        Backroom.remove_listener(self._on_jobs)

    def _on_jobs(self, job_id=None):
        """Backroom changed: the running count on the tools button"""
        badge = self._running_badge()
        if (badge and badge.label) == (self._tools_btn.badge and self._tools_btn.badge.label):
            return
        self._tools_btn.badge = badge
        try:
            self._tools_btn.update()
        except RuntimeError:
            Backroom.remove_listener(self._on_jobs)     # not on the page any more

    def _open_tools(self, e):
        """the app level views as a grid of tiles (icon + label), a tap switches to it"""
        page = self.page    # the header can be rebuilt while the dialog is open, keep the page
        def pick(route: str):
            page.pop_dialog()
            self.navigator(route)

        tiles = self.tool_tiles(pick)
        tile, gap, columns = 120, 10, 2      # square tiles, the dialog is as high as its rows
        rows = (len(tiles) + columns - 1) // columns
        self.page.show_dialog(AppDialog(fit_width=False,
            modal=False,
            content_padding=ft.Padding.all(15),
            actions_padding=ft.Padding.all(0),
            content=ft.Container(
                width=columns * tile + (columns - 1) * gap,
                height=rows * tile + (rows - 1) * gap,
                content=ft.GridView(controls=tiles, runs_count=columns, child_aspect_ratio=1.0, spacing=gap, run_spacing=gap),
            ),
        ))

    _TOOL_KEYS = {
        "translate": "nav.translate",
        "contacts": "nav.characters",
        "image": "nav.image_generation",
        "gallery": "nav.gallery",
        "transcribe": "nav.transcribe",
        "backroom": "nav.backroom",
        "notes": "nav.notes",
        "cameras": "nav.cameras",
    }

    @classmethod
    def offered_tools(cls) -> list[tuple[str, str, str]]:
        """(route, icon, label) of each tool the hub can serve (Capabilities) and the user may use, in TOOLS order"""
        return [(route, icon, t(cls._TOOL_KEYS[route]) if route in cls._TOOL_KEYS else label)
                for route, icon, label, needs in TOOLS
                if Capabilities.has(*needs) and (route != CAMERAS or Hub.camera_access())]

    @classmethod
    def tool_tiles(cls, on_pick, current: str | None = None) -> list[ft.Control]:
        """a tile (icon + label) per offered tool, on_pick(route) on a tap. the tools dialog shows these, current is framed"""
        return [
            ft.Container(
                bgcolor=theme.SURFACE_3,
                border_radius=theme.RADIUS,
                border=ft.Border.all(2, theme.ACCENT) if route == current else None,
                padding=8,
                ink=True,
                on_click=lambda e, r=route: on_pick(r),
                tooltip=label,
                data=route,
                content=ft.Column(
                    [ft.Icon(icon, size=theme.scaled(32), badge=cls._running_badge() if route == BACKROOM else None),
                     ft.Text(label, text_align=ft.TextAlign.CENTER, color=theme.TEXT)],
                    alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=6,
                    tight=True,
                ),
            )
            for route, icon, label in cls.offered_tools()
        ]

    @classmethod
    def tool_rows(cls, on_pick, current: str | None = None) -> list[ft.Control]:
        """#249 a list row (icon + label) per offered tool, on_pick(route) on a tap. the tools menu on the left shows
        these, current is framed. the Backroom row shows how many jobs and passes run"""
        return [
            ft.Container(
                content=ft.Row(
                    [ft.Icon(icon, size=theme.scaled(24), color=theme.TEXT, badge=cls._running_badge() if route == BACKROOM else None),
                     ft.Text(label, color=theme.TEXT, expand=True)],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                border_radius=theme.RADIUS,
                border=ft.Border.all(2, theme.ACCENT) if route == current else None,
                ink=True,
                on_click=lambda e, r=route: on_pick(r),
                data=route,
            )
            for route, icon, label in cls.offered_tools()
        ]

    def tools_menu(self, current: str) -> "ToolsMenu":
        """#249 the parent menu of the tool pages (SideMenu), characters included: the tools as a vertical list, current
        framed. while it shows, the page hides the tools button (show_tools_button)"""
        return ToolsMenu(self.navigator, current)

    @property
    def tools_button_shown(self) -> bool:
        return self._tools_btn is not None and self._tools_btn.visible is not False

    def show_tools_button(self, visible: bool) -> None:
        """#249 hidden while the tools menu is on the left, the same tools would be there twice"""
        if self._tools_btn is None or self._tools_btn.visible == visible:
            return
        self._tools_btn.visible = visible
        try:
            self._tools_btn.update()
        except RuntimeError:
            pass    # not on the page yet: drawn with it

    def set_contact(self, contact: Contact):
        self.contact = contact
        self.contact_name.value = self.contact.get_name()
        name = self.contact.get_latest_profile_image_name()
        if name:
            self.profile_label.src = Paths.image_src(Paths.get_image_path() / name, self.page.web)
        else:
            self.profile_label.src = theme.profile_placeholder(self.contact.get_gender())
        if self.page:
            self.update()

    def _open_profile(self, e):
        if self.on_open_profile:
            self.on_open_profile()

    def handle_go_back(self, e):
        if self.on_go_back:
            self.on_go_back()

    def handle_open_menu(self, e):
        self.navigator("settings")


class ToolsMenu(ft.ListView):
    """#249 the offered tools as a vertical list on the left of a tool page (Header.tools_menu), the open one framed.
    a tap switches to the tool like in the tools dialog. the Backroom row follows the running jobs"""

    def __init__(self, navigator, current: str):
        self._navigator = navigator
        self._current = current
        self._running = Backroom.running_count()    # the count the Backroom row shows
        super().__init__(controls=Header.tool_rows(navigator, current), spacing=4, padding=0, expand=True)

    def did_mount(self):
        Backroom.add_listener(self._on_jobs)

    def will_unmount(self):
        Backroom.remove_listener(self._on_jobs)

    def _on_jobs(self, job_id=None):
        """Backroom changed: the rows again when the running count on the Backroom row changed"""
        running = Backroom.running_count()
        if running == self._running:
            return
        self._running = running
        self.controls = Header.tool_rows(self._navigator, self._current)
        try:
            self.update()
        except RuntimeError:
            Backroom.remove_listener(self._on_jobs)     # not on the page any more
