"""#249 what went into one image: the prompts, model, resolution, seed, steps, cfg and face reference the hub stored when
it generated it (Hub.get_image_generation), and where it is from when the page knows it (the gallery's contact, date and
conversation). the image and gallery pages show it in a SideDock: docked to the right of the images on a wide window,
over them on a narrow one, like the chat's files"""
import asyncio
from datetime import datetime, timezone
import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t
from app.utils import Hub, Paths
from .image import Image
from .files_panel import FilesPanel

from rueckgrat_client.common import get_logger
logger = get_logger()

THUMB_EDGE = 160        # the image the details are about, at the top
REFERENCE_EDGE = 64     # the face reference


def local_time(created_at, fmt: str = "%Y-%m-%d") -> str:
    """the hub stores UTC ("2026-10-30 18:40:10"), shown in this device's time zone"""
    try:
        return datetime.fromisoformat(str(created_at)).replace(tzinfo=timezone.utc).astimezone().strftime(fmt)
    except ValueError:
        return str(created_at or "")[:16 if "%H" in fmt else 10]


class ImageDetailsPanel(ft.Container):
    WIDTH = FilesPanel.WIDTH    # docked on a wide window, like the files
    # the generation's fields in the order shown, the others the hub may add follow under their own name
    LABELS = (("positive_prompt", "Prompt"), ("negative_prompt", "Negative prompt"), ("model", "Model"),
              ("resolution", "Resolution"), ("seed", "Seed"), ("steps", "Steps"), ("cfg", "CFG"))
    NOT_SHOWN = {"output", "reference_image_b64", "width", "height", "reference_image_key"}

    def __init__(self, on_close, on_open_conversation=None, on_reuse=None):
        """on_open_conversation(contact_id, conversation_id): the button of an image from a conversation.
        on_reuse(generation): #272 the button that copies the shown generation into the image tool's form"""
        self._on_close = on_close
        self._on_reuse = on_reuse
        self._on_open_conversation = on_open_conversation
        self._file_key: str | None = None
        self._source: dict = {}                             # where the image is from: contact_name, created_at, ids
        self._generations: dict[str, dict] = {}             # file key -> its generation ({}: the hub has none)
        self._load_gen = 0                                  # only the latest load is shown
        self._body = ft.Column(expand=True, scroll=ft.ScrollMode.AUTO, spacing=10)
        header = ft.Row([
            ft.Icon(ft.Icons.INFO_OUTLINE, color=theme.TEXT, size=20),
            ft.Text(t("image_details.title"), color=theme.TEXT, weight=ft.FontWeight.BOLD, size=16, expand=True),
            *([ft.IconButton(icon=ft.Icons.EDIT, icon_size=20, icon_color=theme.TEXT, tooltip=t("image_details.use_settings"),
                             on_click=self._reuse)] if on_reuse else []),
            ft.IconButton(icon=ft.Icons.CLOSE, icon_size=20, icon_color=theme.TEXT, tooltip=t("common.close"),
                          on_click=lambda e: self._on_close()),
        ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        super().__init__(
            content=ft.Column([header, ft.Divider(height=1, color=theme.CODE_BORDER), self._body], expand=True, spacing=4),
            bgcolor=theme.BACKGROUND, padding=ft.Padding(left=12, top=8, right=8, bottom=8),
            top=0, bottom=0, right=0, visible=False,
        )

    @property
    def file_key(self) -> str | None:
        return self._file_key

    def select(self, file_key: str, source: dict | None = None) -> None:
        """the image the details are about, source: where it is from (a gallery row). shown now if the panel is open"""
        self._file_key = file_key
        self._source = source or {}
        self.refresh()

    async def _reuse(self, e=None):
        """#272 the shown image's generation, fetched if it is not loaded yet. none (no image, or the hub has none): nothing"""
        file_key = self._file_key
        if not file_key:
            return
        generation = self._generations.get(file_key)
        if generation is None:
            generation = await asyncio.to_thread(Hub.get_image_generation, file_key)
            if generation:
                self._generations[file_key] = generation
        if generation:
            self._on_reuse(generation)

    def refresh(self) -> None:
        """the selected image's details, only while the panel is open on a page"""
        if self.visible and self._page():
            self.page.run_task(self._load)

    def _page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _show(self, controls: list[ft.Control]) -> None:
        self._body.controls = controls
        if self._page():
            self._body.update()

    async def _load(self):
        self._load_gen += 1
        gen, file_key = self._load_gen, self._file_key
        if not file_key:
            self._show([ft.Text(t("image_details.tap_hint"), color=theme.TEXT_DIM)])
            return
        generation = self._generations.get(file_key)
        if generation is None:
            self._show([ft.Text(t("common.loading"), color=theme.TEXT_DIM)])
            generation = await asyncio.to_thread(Hub.get_image_generation, file_key)
            if gen != self._load_gen:
                return      # another image was selected meanwhile
            if generation is not None:
                self._generations[file_key] = generation
        self._show(self.controls_for(file_key, self._source, generation))

    def controls_for(self, file_key: str, source: dict, generation: dict | None) -> list[ft.Control]:
        """the image, where it is from and its generation. generation {}: the hub has none, None: it could not be asked"""
        image_path = Paths.get_image_path() / file_key
        controls: list[ft.Control] = [ft.Container(alignment=ft.Alignment.CENTER, content=Image(image_path, max_edge=THUMB_EDGE))]
        controls += self._source_rows(source)
        if generation is None:
            controls.append(ft.Text(t("image_details.hub_error"), color=theme.ERROR))
        elif not generation:
            controls.append(ft.Text(t("image_details.no_info"), color=theme.TEXT_DIM))
        else:
            controls += [self._field(label, value) for label, value in self.fields(generation)]
            reference = generation.get("reference_image_key")
            if reference:
                controls.append(self._reference(reference))
        return controls

    @classmethod
    def fields(cls, generation: dict) -> list[tuple[str, str]]:
        """(label, text) of the generation's values in the order of LABELS, then the ones this app does not know yet"""
        values = dict(generation)
        if values.get("width") and values.get("height"):
            values["resolution"] = f"{values['width']} × {values['height']}"
        known = {key for key, _ in cls.LABELS}
        rows = [(label, str(values[key])) for key, label in cls.LABELS if values.get(key) not in (None, "")]
        rows += [(key.replace("_", " ").capitalize(), str(value)) for key, value in values.items()
                 if key not in known and key not in cls.NOT_SHOWN and value not in (None, "")]
        return rows

    def _source_rows(self, source: dict) -> list[ft.Control]:
        rows = []
        if "contact_name" in source:
            rows.append(self._field("Contact", source.get("contact_name") or "image tool"))
        if source.get("created_at"):
            rows.append(self._field("Created", local_time(source["created_at"], "%Y-%m-%d %H:%M")))
        contact_id, conversation_id = source.get("contact_id"), source.get("conversation_id")
        if contact_id is not None and conversation_id is not None and self._on_open_conversation:
            rows.append(ft.TextButton(t("image_details.open_conversation"), icon=ft.Icons.CHAT, style=theme.STYLES["button"]["style"],
                                      on_click=lambda e: self._on_open_conversation(contact_id, conversation_id)))
        return rows

    @staticmethod
    def _field(label: str, value: str) -> ft.Control:
        return ft.Column(spacing=2, controls=[
            ft.Text(label, size=12, color=theme.TEXT_LABEL),
            ft.Text(value, color=theme.TEXT, selectable=True),
        ])

    @staticmethod
    def _reference(file_key: str) -> ft.Control:
        """the face reference: the profile image the image was made to look like"""
        image_path = Paths.get_image_path() / file_key
        if not image_path.exists():
            Hub.download_file(f"images/{file_key}", Paths.get_image_path())
        return ft.Column(spacing=2, controls=[
            ft.Text(t("image_details.face_reference"), size=12, color=theme.TEXT_LABEL),
            ft.Row(spacing=8, controls=[
                Image(image_path, size=(REFERENCE_EDGE, REFERENCE_EDGE), fit=ft.BoxFit.COVER),
                ft.Text(file_key, size=11, color=theme.TEXT_DIM, selectable=True, expand=True),
            ]),
        ])
