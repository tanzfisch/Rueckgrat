"""#249 a page's content with its parent's menu on the left, like a context menu that belongs to a dialog. the parent is
defined, not the page before in the stack: the contacts are the menu of the conversations page (ContactsPage.menu), a
contact's conversations the menu of the chat page (ConversationsPage.menu), the app tools the menu of the tool pages, the characters page included
(Header.tools_menu). the parent page is gone once its child shows, so its class builds only the list, not the page.
the menu shows from MENU_MIN_WIDTH on and is hidden below it (never over the content); it is built the first time it
shows, so a narrow window does not load it. the page attaches it when it shows (the window's resizes reach it, chained
like FilesDock) and detaches it when it leaves, before the listeners it attached earlier"""
import flet as ft
from app.ui import theme
from app.ui.theme import ASSETS_DIR
from .files_dock import MENU_MIN_WIDTH, MENU_WIDTH, side_width

LOGO_HEIGHT = 36         # the R of the logo
LOGO_TEXT_SIZE = 46      # the rest of the name after it, its capitals about as tall as the R
LOGO_DESCENT = 14        # the R stands on the text's baseline, not under the g


class SideMenu(ft.Row):
    def __init__(self, content: ft.Control, build=None, on_shown=None):
        """content: the page's own content (expands). build(): the menu control, None for a page without a parent.
        on_shown(shown): the menu was shown or hidden (the tool pages hide the header's tools button meanwhile)"""
        self._build = build
        self._on_shown = on_shown
        self._menu = None           # built on its first show
        self._shown = False
        self._prev_resize = None
        self._list = ft.Container(expand=True)
        self._column = ft.Container(
            content=ft.Column([self._logo(), self._list], spacing=16, expand=True),
            width=MENU_WIDTH,
            visible=False,
            padding=ft.Padding(left=12, top=20, right=8, bottom=20),
            border=ft.Border(right=ft.BorderSide(1, theme.CODE_BORDER)),
        )
        super().__init__([self._column, content], expand=True, spacing=0,
                         vertical_alignment=ft.CrossAxisAlignment.STRETCH)

    @property
    def is_shown(self) -> bool:
        return self._shown

    def content_left(self) -> int:
        """how far the page's content starts from the window's left edge: the menu's width while it shows"""
        return self._column.width if self._shown else 0

    @staticmethod
    def _logo() -> ft.Control:
        """the menu's header: the logo as the R of Rückgrat"""
        return ft.Row([
            ft.Container(
                content=ft.Image(src=f"{ASSETS_DIR}/icons/logo.png", height=LOGO_HEIGHT, fit=ft.BoxFit.CONTAIN,
                                 color=theme.TEXT, color_blend_mode=ft.BlendMode.SRC_IN),
                padding=ft.Padding(left=10, top=0, right=0, bottom=LOGO_DESCENT),
            ),
            ft.Text("ückgrat", size=LOGO_TEXT_SIZE, weight=ft.FontWeight.BOLD, color=theme.TEXT),
        ], spacing=1, vertical_alignment=ft.CrossAxisAlignment.END)

    def set_build(self, build) -> None:
        """the parent's menu builder, once the page knows what it shows (e.g. the chat its contact)"""
        self._build = build
        self._menu = None

    def attach(self) -> None:
        """the page shows: the menu follows the window's width"""
        page = self._page()
        if page and page.on_resize != self._on_resize:
            self._prev_resize = page.on_resize
            page.on_resize = self._on_resize
        self._relayout()

    def detach(self) -> None:
        """the page leaves: the resize listener before it is given back"""
        page = self._page()
        if page and page.on_resize == self._on_resize:
            page.on_resize = self._prev_resize

    def _page(self):
        """the page, None while the menu is not on one (flet raises then)"""
        try:
            return self.page
        except RuntimeError:
            return None

    def _layout(self) -> bool:
        """shown or hidden for the window's width, True if that changed"""
        page = self._page()
        show = self._build is not None and bool(page) and (page.width or 0) >= MENU_MIN_WIDTH
        if show and self._menu is None:
            self._menu = self._build()
            self._list.content = self._menu
        show = show and self._menu is not None
        changed, self._shown = show != self._shown, show
        self._column.visible = show
        self._column.width = side_width(page.width if page else 0)
        return changed

    def _relayout(self) -> None:
        changed = self._layout()
        if self._page():
            self.update()
        if changed and self._on_shown:
            self._on_shown(self._shown)

    def _on_resize(self, e) -> None:
        if self._page():
            self._relayout()
        if self._prev_resize:
            self._prev_resize(e)
