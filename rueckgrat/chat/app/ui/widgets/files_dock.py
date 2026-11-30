"""a page's content with a panel on the right (SideDock): docked to the right of the content on a wide window, over all
of it on a narrow one. FilesDock is that with the FilesPanel of a contact's files (ContactFiles), the image and gallery
pages use it with the ImageDetailsPanel. the page attaches it when it shows (the window's resizes reach it, chained like
ChatPage's other listeners) and detaches it when it leaves"""
import flet as ft
from app.ui import theme
from .files_panel import FilesPanel
from .centered_body import CONTENT_MAX_WIDTH

# from this window width on the panel docks to the right of the content, below it covers the content.
# material's "expanded" window class: room for the panel and a conversation of about 500
WIDE_MIN_WIDTH = 840
# #249 the second stage: from this window width on a page also shows its parent's menu on the left (SideMenu), below it
# is hidden. the menu is as wide as the right panel, so what is left beside it is still a wide window (840): the menu,
# a conversation of about 500 and the docked files panel
MENU_WIDTH = FilesPanel.WIDTH
MENU_MIN_WIDTH = WIDE_MIN_WIDTH + MENU_WIDTH    # 1200
# #249 the third stage: from this window width on the panel opens by itself, there is room for the menu, the page's body
# at its full width (CenteredBody, with the page's margins) and the panel. below it again a panel it opened closes
# #249 the menu on the left and the panel on the right grow a little with the window from MENU_MIN_WIDTH on: SIDE_GROWTH
# of each pixel more, at most SIDE_MAX_WIDTH
SIDE_GROWTH = 0.1
SIDE_MAX_WIDTH = 480
# the window where both sides at their grown width, the page's margins and the body at CONTENT_MAX_WIDTH fit:
# W = 2 * (MENU_WIDTH + SIDE_GROWTH * (W - MENU_MIN_WIDTH)) + 2 * 20 + CONTENT_MAX_WIDTH
PANEL_MIN_WIDTH = round((2 * (MENU_WIDTH - SIDE_GROWTH * MENU_MIN_WIDTH) + 2 * 20 + CONTENT_MAX_WIDTH) / (1 - 2 * SIDE_GROWTH))   # 2150


def side_width(window_width: float) -> int:
    """the width of the menu on the left and of a docked panel on the right for the window's width"""
    grown = MENU_WIDTH + SIDE_GROWTH * max(0, (window_width or 0) - MENU_MIN_WIDTH)
    return int(min(SIDE_MAX_WIDTH, grown))


class SideDock(ft.Stack):
    """content and a panel on its right (FilesPanel, ImageDetailsPanel: a container placed at the right edge, with its
    WIDTH). it shows only when it was opened: wide, a WIDTH column at the right edge with a line to the content, else
    over all of the content"""

    def __init__(self, content: ft.Control, panel: ft.Control, auto_open=None):
        """auto_open(): opens the panel with what it shows, from PANEL_MIN_WIDTH on (None: it never opens by itself)"""
        self._body = ft.Container(content=content, left=0, top=0, right=0, bottom=0)   # all of it, or all but the docked panel
        self._panel = panel
        self._prev_resize = None
        self._auto_open = auto_open
        self._auto_wide = False         # the window was at least PANEL_MIN_WIDTH
        self._auto_opened = False       # the panel is open because the window got that wide, not by the user
        super().__init__([self._body, self._panel], expand=True)

    @property
    def is_open(self) -> bool:
        return self._panel.visible

    @property
    def is_wide(self) -> bool:
        """the panel docks beside the content (the window is at least WIDE_MIN_WIDTH)"""
        page = self._page()
        return bool(page) and (page.width or 0) >= WIDE_MIN_WIDTH

    def open_panel(self) -> None:
        self._auto_opened = False
        self._panel.visible = True
        self._relayout()

    def toggle_panel(self) -> None:
        self._auto_opened = False
        self._panel.visible = not self._panel.visible
        self._relayout()

    def close(self) -> None:
        self._auto_opened = False
        self._panel.visible = False
        self._relayout()

    def attach(self) -> None:
        """the page shows: the dock follows the window's width"""
        page = self._page()
        if page and page.on_resize != self._on_resize:
            self._prev_resize = page.on_resize
            page.on_resize = self._on_resize
        self._auto_wide = False         # a page shown on a very wide window opens its panel
        self._auto()
        self._layout()

    def detach(self) -> None:
        """the page leaves: the resize listener before it is given back"""
        page = self._page()
        if page and page.on_resize == self._on_resize:
            page.on_resize = self._prev_resize

    def _page(self):
        """the page, None while the dock is not on one (flet raises then)"""
        try:
            return self.page
        except RuntimeError:
            return None

    def _auto(self) -> None:
        """the window grew to PANEL_MIN_WIDTH: the panel opens if it is closed. it shrank below: closes if it opened so.
        the user's open or close is kept until the window crosses PANEL_MIN_WIDTH again"""
        page = self._page()
        wide = bool(page) and (page.width or 0) >= PANEL_MIN_WIDTH
        if wide and not self._auto_wide and not self._panel.visible and self._auto_open:
            self._auto_open()
            self._auto_opened = self._panel.visible
        elif not wide and self._auto_wide and self._auto_opened:
            self._panel.visible = False
            self._auto_opened = False
        self._auto_wide = wide

    def _layout(self) -> None:
        wide = self.is_wide
        page = self._page()
        width = side_width(page.width if page else 0)
        self._panel.left = None if wide else 0
        self._panel.width = width if wide else None
        self._panel.border = ft.Border(left=ft.BorderSide(1, theme.CODE_BORDER)) if wide else None
        self._body.right = width if wide and self._panel.visible else 0

    def _relayout(self) -> None:
        self._layout()
        if self._page():
            self.update()

    def _on_resize(self, e) -> None:
        if self._page():
            self._auto()
            self._relayout()
        if self._prev_resize:
            self._prev_resize(e)


class FilesDock(SideDock):
    def __init__(self, content: ft.Control, source=None):
        """source(): the files the panel opens on by itself (ContactFiles), None while there are none"""
        self._source = source
        super().__init__(content, FilesPanel(on_close=self.close), auto_open=self._auto_show if source else None)

    def _auto_show(self) -> None:
        source = self._source()
        if source is not None:
            self._panel.show(source)

    def toggle(self, source) -> None:
        """opens the panel on source's files (ContactFiles), or closes it when it is open"""
        self._auto_opened = False
        if self._panel.visible:
            self._panel.visible = False
        else:
            self._panel.show(source)
        self._relayout()

    def refresh(self) -> None:
        """the files may have changed (a reply wrote some): listed again, only when the panel is open"""
        self._panel.refresh()
