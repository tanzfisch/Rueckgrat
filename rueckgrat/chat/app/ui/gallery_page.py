import asyncio
import flet as ft
from rueckgrat_client.common.i18n import t
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import Header, Image
# from their modules: the widgets package imports this page (profile_image) before it has them
from app.ui.widgets.files_dock import SideDock
from app.ui.widgets.side_menu import SideMenu
from app.ui.widgets.image_details import ImageDetailsPanel, local_time
from app.utils import Hub, Paths
from rueckgrat_client.common import get_logger

logger = get_logger()

PAGE_SIZE = 36          # images per hub request, the next page loads when the grid is scrolled near its end
THUMB_SIZE = 160        # max tile width, the grid fits as many columns as the width allows
LOAD_MORE_PX = 600      # scroll distance to the end at which the next page is asked for
IMAGE_TIMEOUT = 120     # seconds a tile waits for its download (mobile data, a queue of downloads), then a warning


def _update(control: ft.Control):
    try:
        control.update()
    except RuntimeError:
        pass  # not on the page (anymore)


async def broken_image_fallback(slot: ft.Container, image_path, is_active=lambda: True):
    """the Image widget waits for its file forever: if the download failed (token ran out, hub down, an upload
    the hub lost and can't generate again) warn instead"""
    await asyncio.sleep(IMAGE_TIMEOUT)
    if is_active() and not image_path.exists():
        slot.content = ft.Icon(ft.Icons.BROKEN_IMAGE, color=theme.ERROR, tooltip=t("gallery.load_error"))
        _update(slot)


class GalleryPage(BasePage):
    """all images of the user across all contacts (and the image tool), newest first, as a grid.
    the hub pages them (GET /gallery), each tile downloads its image into the image cache through the download queue
    and is the chat's Image widget: a tap opens it full screen with save and share.
    #249 the info button on a tile selects it for the details on the right and opens them if they are closed
    (ImageDetailsPanel in a SideDock; the header info button opens or closes them; a wide window opens them with the
    page). a tap still only opens the image full screen. the tools are the menu on the left of a very wide window
    (SideMenu). with on_select it is a picker (e.g. in a dialog): no header, no details, no menu, no info button on
    the tiles, a tap calls on_select(file_key) instead"""

    def __init__(self, navigator, on_select=None):
        super().__init__(navigator)
        self.on_select = on_select
        self.details_btn = None if on_select else ft.IconButton(
            icon=ft.Icons.INFO_OUTLINE,
            tooltip=t("gallery.image_details"),
            width=40,
            height=40,
            style=theme.STYLES["icon_button"]["style"],
            on_click=lambda e: self.toggle_details(),
        )
        self.header = None if on_select else Header(navigator, selected_contact=False, actions=[self.details_btn])
        if self.header:
            self.header.on_go_back = self.on_go_back
        self._active = False
        self._loading_page = False
        self._next_offset: int | None = 0
        self._shown: set[str] = set()
        self.status = ft.Text(t("common.loading"), color=theme.TEXT_DIM)
        self.grid = ft.GridView(
            expand=True,
            max_extent=THUMB_SIZE,
            child_aspect_ratio=0.8,     # room for the label under the image
            spacing=8,
            run_spacing=8,
            on_scroll=self._on_scroll,
            scroll_interval=200,
        )
        content = ft.Container(
            expand=True,
            margin=20,
            content=ft.Column(expand=True, controls=[c for c in (self.header, self.status, self.grid) if c]),
        )
        if on_select:
            self.details = self.details_dock = self.side_menu = None
            self.controls = [content]
        else:
            self.details = ImageDetailsPanel(on_close=lambda: self.details_dock.close(), on_open_conversation=self._open_conversation,
                                             on_reuse=self._reuse)
            self.details_dock = SideDock(content, self.details, auto_open=self._auto_details)
            self.side_menu = SideMenu(self.details_dock, build=lambda: self.header.tools_menu("gallery"),
                                      on_shown=lambda shown: self.header.show_tools_button(not shown))
            self.controls = [self.side_menu]

    def on_go_back(self, e=None):
        self.navigator.back()

    def on_enter(self, **kwargs):
        self._active = True
        if self.details_dock is not None:
            self.details_dock.attach()
            if self.details_dock.is_wide and not self.details_dock.is_open:
                self.toggle_details()   # a wide window has room for them beside the images
            self.side_menu.attach()     # after the dock: its resize listener is given back first
        self.page.run_task(self._load_page)

    def on_leave(self):
        self._active = False
        if self.details_dock is not None:
            self.side_menu.detach()
            self.details_dock.detach()

    def _auto_details(self):
        """#249 a very wide window: the details open by themselves"""
        self.details.visible = True
        self.details.refresh()

    def toggle_details(self):
        """the selected image's details on the right, or closed"""
        self.details_dock.toggle_panel()
        self.details.refresh()

    def _show_details(self, filename: str, item: dict):
        """the info button on a tile: select it and open the details if they are closed"""
        self.details.select(filename, item)
        if not self.details_dock.is_open:
            self.details_dock.open_panel()
            self.details.refresh()

    def _reuse(self, generation: dict):
        """#272 the image tool opens with this image's generation in its form"""
        self.navigator("image", reuse=generation)

    def _open_conversation(self, contact_id: int, conversation_id: int):
        self.navigator("chat", contact_id=contact_id, conversation_id=conversation_id)

    def _on_scroll(self, e: ft.OnScrollEvent):
        if e.max_scroll_extent - e.pixels < LOAD_MORE_PX:
            self.page.run_task(self._load_page)

    async def _load_page(self):
        if self._loading_page or self._next_offset is None:
            return
        self._loading_page = True
        try:
            tiles = []
            # the hub leaves out images it can't serve, so a page may come back short or empty: ask on until there is something
            while not tiles and self._next_offset is not None:
                result = await asyncio.to_thread(Hub.get_gallery, self._next_offset, PAGE_SIZE)
                if not self._active:
                    return
                if result is None:
                    self.status.value = t("gallery.load_images_error")
                    self.status.color = theme.ERROR
                    self.status.visible = True
                    _update(self.status)
                    return  # _next_offset stays, the next scroll tries again
                self._next_offset = result.get("next_offset")
                tiles = [self._tile(item) for item in result.get("images", []) if item.get("file_key") and item["file_key"] not in self._shown]
            self.grid.controls += tiles
            self.status.visible = not self.grid.controls
            self.status.value = t("gallery.empty")
            self.status.color = theme.TEXT_DIM
            _update(self.status)
            _update(self.grid)
        except Exception as e:
            logger.error(f"failed to show the gallery {repr(e)}")
        finally:
            self._loading_page = False

    def _tile(self, item: dict) -> ft.Control:
        filename = item["file_key"]
        self._shown.add(filename)
        image_path = Paths.get_image_path() / filename
        if not image_path.exists():
            Hub.download_file(f"images/{filename}", Paths.get_image_path())
        slot = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            border_radius=8,
            content=Image(image_path, size=(THUMB_SIZE, THUMB_SIZE), fit=ft.BoxFit.COVER,
                          on_info=None if self.on_select else lambda: self._show_details(filename, item)),
        )
        if self.on_select:
            slot.content.on_tap = lambda e: self.on_select(filename)
        self.page.run_task(broken_image_fallback, slot, image_path, lambda: self._active)
        label = f"{item.get('contact_name') or 'image tool'} · {local_time(item.get('created_at'))}"
        return ft.Column(
            spacing=2,
            controls=[slot, ft.Text(label, size=11, color=theme.TEXT_DIM, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)],
        )
