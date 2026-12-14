import re
import flet as ft
from urllib.parse import urlparse
from app.ui import theme
from app.ui.widgets.image_grid import ImageGrid
from app.ui.widgets.markdown_blocks import MarkdownBlocks
from rueckgrat_client.common.remote_images import remote_images

from rueckgrat_client.common import get_logger
logger = get_logger()


FAVICON_SIZE = 20   # source buttons: the favicon and its fallback icon

class BubbleActions(ft.Row):
    """the row of small buttons under a bubble, e.g. play and the sources of a web search"""
    def __init__(self):
        super().__init__(spacing=4, wrap=True, visible=False, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self._mounted = False       # shown on the page (did_mount .. will_unmount): only then a loaded favicon is shown
        self._loading = False       # a background thread is fetching the missing favicons
        self._pending_favicons: list[tuple[str, ft.IconButton]] = []     # (favicon url, its button) still to load

    def did_mount(self):
        super().did_mount()
        self._mounted = True
        self._start_loading()

    def will_unmount(self):
        self._mounted = False
        super().will_unmount()

    def add_button(self, button: ft.Control) -> ft.Control:
        self.controls.append(button)
        self.visible = True
        return button

    def set_sources(self, sources: list[dict]):
        """a link button per page the answer's web search used, with the site's favicon (a globe if it has none). the
        favicon is never given to Flutter as a url: on the Linux full desktop client loading an https image there crashes
        it, so it is fetched in Python, the globe shows until then. called before or after the row is on the page"""
        self.controls = [c for c in self.controls if c.data != "source"]
        self._pending_favicons = []
        for source in sources:
            url = source.get("url")
            if not url:
                continue

            async def open_url(e, url=url):
                await ft.UrlLauncher().launch_url(url)

            button = ft.IconButton(
                icon=self._globe(),
                tooltip=source.get("title") or url,
                data="source",
                on_click=open_url,
            )
            favicon_url = self._favicon_url(url)
            if favicon_url:
                cached = remote_images.cached(favicon_url)
                if cached:
                    button.icon = self._favicon(cached)
                else:
                    self._pending_favicons.append((favicon_url, button))
            self.add_button(button)
        self._start_loading()

    def _favicon_url(self, url: str) -> str | None:
        """the site's favicon url of a web link, None for anything else"""
        parsed = urlparse(url)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            return None
        return f"{parsed.scheme}://{parsed.netloc}/favicon.ico"

    def _globe(self) -> ft.Icon:
        return ft.Icon(ft.Icons.PUBLIC, size=FAVICON_SIZE)

    def _favicon(self, icon: bytes) -> ft.Image:
        return ft.Image(src=icon, width=FAVICON_SIZE, height=FAVICON_SIZE, error_content=self._globe())

    def _start_loading(self):
        """fetches the missing favicons on one background thread, once the row is on the page"""
        if self._mounted and self._pending_favicons and not self._loading:
            self._loading = True
            self.page.run_thread(self._load_favicons)

    def _load_favicons(self):
        """the missing favicons, one after the other, each shown as it arrives. one that does not load leaves the globe"""
        try:
            while self._mounted and self._pending_favicons:
                favicon_url, button = self._pending_favicons.pop(0)
                icon = remote_images.get(favicon_url)
                if icon and self._mounted:
                    button.icon = self._favicon(icon)
                    try:
                        button.update()
                    except Exception:
                        return  # the chat was left meanwhile
        finally:
            self._loading = False


class ChatBubble(ft.Container):
    def __init__(self, role: str, content: str, image_filepaths: list[str] | None = None, **kwargs):
        self.body = ft.Column(spacing=8, tight=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        # the message's text below its images, on the colour its role's style gives the bubble (the chat page's styles)
        self.blocks = MarkdownBlocks(theme.STYLES.get(f"chat_{role}", theme.STYLES["chat_assistant"])["bgcolor"], tags=True)
        super().__init__(
            content=self.body,            
            **kwargs,
        )
        self.role = role
        self.image_filepaths: list[str] = list(dict.fromkeys(image_filepaths or []))   # in order, no duplicates
        self.action_row = BubbleActions()   # shown under the bubble by the chat page
        self.raw_content = ""
        self.append_content(content)

    def _clear(self):
        self.body.controls.clear()

    def clear_content(self):
        self.raw_content = ""

    def copy_text(self) -> str:
        """the whole message as its markdown, without the [IMAGE: ...] and [MOOD: ...] tags"""
        return re.sub(r"[ \t]*\[(?:IMAGE|MOOD):\s*.*?\]", "", self.raw_content).strip()

    def append_content(self, content: str):
        try:
            self.raw_content += content
            self._clear()
            if self.image_filepaths:
                self.body.controls.append(ImageGrid(self.image_filepaths, ft.Alignment.CENTER_RIGHT if self.role == "user" else ft.Alignment.CENTER_LEFT))
            self.blocks.set_text(self.raw_content)
            self.body.controls.append(self.blocks)
        except Exception as e:
            logger.error(f"failed to append content: {repr(e)}")

    def add_image(self, image_filepath: str):
        """adds an image (placeholder until the file exists) to a bubble that is already shown, a known one is skipped"""
        if image_filepath in self.image_filepaths:
            return
        self.image_filepaths.append(image_filepath)
        self.append_content("")     # rebuilds the controls, with the images first
        if self.page:
            self.update()


class OneLineBubble(ft.Container):
    def __init__(self, text: str = "", data=None, on_clicked=None, **kwargs):
        self.on_clicked = on_clicked
        self.label = ft.Text(text, text_align=ft.TextAlign.CENTER)
        super().__init__(
            content=self.label,
            alignment=ft.Alignment.CENTER,
            on_click=self._on_click,
            data=data,
            **theme.STYLES["one_line_bubble"],
            **kwargs,
        )

    def set(self, text, data=None):
        self.label.value = text
        self.data = data

    def _on_click(self, e):
        if self.on_clicked:
            self.on_clicked(self.label.value, self.data)