import re
import flet as ft
from urllib.parse import urlparse
from app.ui import theme
from app.ui.widgets.image_grid import ImageGrid
from app.ui.widgets.markdown_blocks import MarkdownBlocks

from app.common import get_logger
logger = get_logger()


FAVICON_SIZE = 20   # source buttons: the favicon and its fallback icon

class BubbleActions(ft.Row):
    """the row of small buttons under a bubble, e.g. play and the sources of a web search"""
    def __init__(self):
        super().__init__(spacing=4, wrap=True, visible=False, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def add_button(self, button: ft.Control) -> ft.Control:
        self.controls.append(button)
        self.visible = True
        return button

    def set_sources(self, sources: list[dict]):
        """a link button per page the answer's web search used, with the site's favicon (a globe if it has none)"""
        self.controls = [c for c in self.controls if c.data != "source"]
        for source in sources:
            url = source.get("url")
            if not url:
                continue

            async def open_url(e, url=url):
                await ft.UrlLauncher().launch_url(url)

            parsed = urlparse(url)
            self.add_button(ft.IconButton(
                icon=ft.Image(
                    src=f"{parsed.scheme}://{parsed.netloc}/favicon.ico",
                    width=FAVICON_SIZE, height=FAVICON_SIZE,
                    error_content=ft.Icon(ft.Icons.PUBLIC, size=FAVICON_SIZE),
                ),
                tooltip=source.get("title") or url,
                data="source",
                on_click=open_url,
            ))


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