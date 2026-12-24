import asyncio
import os
import uuid
from pathlib import Path
import flet as ft
from rueckgrat_client.common.i18n import t
from app.ui import theme

from app.ui import BasePage
from app.ui.widgets import ChatBubble, Header, ImageGrid, ImageDetailsPanel, SideDock, SideMenu, SubmitKeys, CenteredBody
from app.utils import Hub, Paths, Capabilities, RueckgratConfig
from rueckgrat_client.common import (get_logger, Debounce, ImageRequest, IMAGE_RESOLUTIONS, DEFAULT_IMAGE_RESOLUTION, resolution_text, image_resolution,
                        IMAGE_QUALITIES, DEFAULT_IMAGE_QUALITY, exact_steps, MAX_IMAGE_BATCH, image_batch, image_seed)

logger = get_logger()

ASSETS_DIR = os.getenv("FLET_ASSETS_DIR") or "assets"
DEFAULT_NEGATIVE = ImageRequest.model_fields["negative_prompt"].default    # what the hub uses without a negative prompt
# the negative prompt is muted and italic, to tell it apart from the positive one
NEGATIVE_TEXT = {True: "#949494", False: "#4C5759"}    # by theme.is_dark()
IMAGE_TIMEOUT = 30    # seconds a stored image may take to arrive in the cache, then the slot shows a warning


def _update(control: ft.Control):
    try:
        control.update()
    except RuntimeError:
        pass  # not on the page (anymore)


def _generating(text: str) -> ft.Row:
    """the loading gif of the Image widget (same path and size) and a text"""
    return ft.Row(tight=True, controls=[
        ft.Image(src=f"{ASSETS_DIR}/icons/loading.gif", width=32, height=32, fit=ft.BoxFit.CONTAIN),
        ft.Text(text),
    ])


class ImagePage(BasePage):
    """image generation tool: a prompt in, the generated image below it. tap opens it full screen (save, share).
    the pages are rebuilt on every visit, so the history is not kept here: the hub stores the prompts per user
    (GET /generated-images, also the ones still generating) and the page loads them when it opens. a live result
    fills the entry with the same request id.
    #249 the details of the last generated image, or of the one whose info button was pressed, on the right
    (ImageDetailsPanel in a SideDock; that button also opens them, the header info button opens or closes them; a wide
    window opens them with the page). a tap still only opens the image full screen. the tools are the menu on the left
    of a very wide window (SideMenu)"""

    def __init__(self, navigator):
        super().__init__(navigator)
        self.details_btn = ft.IconButton(
            icon=ft.Icons.INFO_OUTLINE,
            tooltip=t("gallery.image_details"),
            width=40,
            height=40,
            style=theme.STYLES["icon_button"]["style"],
            on_click=lambda e: self.toggle_details(),
        )
        self.header = Header(navigator, selected_contact=False, actions=[self.details_btn])
        self.header.on_go_back = self.on_go_back
        self._active = False
        self._shown: set[str] = set()                 # file names on the page, a result is shown once
        self._requests: set[str] = set()              # request ids on the page (sent, loaded or arrived), an entry is shown once
        self._pending: dict[str, ft.Container] = {}   # request id -> the slot waiting for its image
        self._loading = ft.Container(alignment=ft.Alignment.CENTER, content=_generating("loading..."))
        self.results = ft.ListView(expand=True, spacing=10, padding=0, auto_scroll=True, controls=[self._loading])
        self._last: tuple | None = None     # prompt, negative prompt, (width, height), quality preset and exact steps of the last request, what retry sends again
        self._submit = SubmitKeys(self.send)           # enter or ctrl+enter sends (user setting), same as the chat
        # the input like the chat's: the fields on top, the buttons in a row below
        self.prompt_box = self._input_field("Describe the image...", max_lines=8)
        # empty: the hub uses DEFAULT_NEGATIVE
        self.negative_box = self._input_field("Negative prompt here...", max_lines=4,
                                              color=NEGATIVE_TEXT[theme.is_dark()], italic=True)
        # a wand at the right end of each field enhances only its own field. both need a positive prompt
        self.positive_wand = self._wand("Enhance prompt (needs a positive prompt)", self._enhance_positive)
        self.negative_wand = self._wand("Generate or improve the negative prompt (needs a positive prompt)", self._enhance_negative)
        # a row, not the field's suffix: flet shows the suffix only while the field is focused or has text
        self.prompt_row = self._field_with_wand(self.prompt_box, self.positive_wand)
        self.negative_row = self._field_with_wand(self.negative_box, self.negative_wand)
        self.send_btn = ft.IconButton(icon=ft.Icons.SEND, icon_size=24, tooltip=t("image.generate"), on_click=self._submit.submit)
        # #271 the settings of a request, each as last chosen (kept in the config): resolution, quality, how many images, seed
        config = RueckgratConfig()
        self._resolution_options = [(r, f"{r}  {resolution_text(*size)}") for r, size in IMAGE_RESOLUTIONS.items()]
        self._quality_options = [(q, q) for q in IMAGE_QUALITIES]
        self.resolution_dd = self._dropdown(self._resolution_options,
                                            config.image_resolution, DEFAULT_IMAGE_RESOLUTION, "resolution", 210, self._on_resolution)
        self.quality_dd = self._dropdown(self._quality_options, config.image_quality, DEFAULT_IMAGE_QUALITY,
                                         "quality", 130, self._on_quality)
        self.batch_dd = self._dropdown([(str(n), f"\u00d7{n}") for n in range(1, MAX_IMAGE_BATCH + 1)],
                                       config.image_batch, "1", "images per request (a grid)", 100, self._on_batch)
        # unlocked: the hub picks a random seed. locked: the seed of the field is sent (a batch: it and the next ones)
        self.seed_lock = ft.IconButton(icon=ft.Icons.LOCK_OPEN, selected_icon=ft.Icons.LOCK, selected=config.image_seed_lock, icon_size=20,
                                       tooltip=t("image.keep_seed"), on_click=self._on_seed_lock)
        self.seed_box = ft.TextField(hint_text=t("image.seed"), dense=True, width=120, border=ft.NoInputBorder(),
                                     text_vertical_align=ft.VerticalAlignment.CENTER,
                                     input_filter=ft.NumbersOnlyInputFilter(), on_change=self._on_seed_change)
        self.retry_btn = ft.IconButton(icon=ft.Icons.REPLAY, icon_size=24, tooltip=t("image.regenerate"),
                                       disabled=True, on_click=Debounce(self.retry))
        # new images only while the hub can make them (Capabilities, live), the earlier ones stay
        self.prompt_bar = Capabilities.bind(ft.Container(
            border_radius=20,
            bgcolor=theme.INPUT_BAR,
            padding=8,
            content=ft.Column(horizontal_alignment=ft.CrossAxisAlignment.STRETCH, controls=[
                self.prompt_row,
                ft.Divider(height=1, thickness=1, color=ft.Colors.WHITE),
                self.negative_row,
                # one row: the settings on the left (wrapping only on a narrow window), the buttons at the right edge, all bottom
                # aligned. the column stretches its children across the prompt bar, else a row is only as wide as its controls
                ft.Row(spacing=8, vertical_alignment=ft.CrossAxisAlignment.END,
                       controls=[
                           ft.Row(expand=True, wrap=True, spacing=8, run_spacing=0, vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                  controls=[self.resolution_dd, self.quality_dd, self.batch_dd, self.seed_lock, self.seed_box]),
                           ft.Row(tight=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.END,
                                  controls=[self.retry_btn, self.send_btn]),
                       ]),
            ]),
        ), "image")
        self.no_image = Capabilities.bind(ft.Text(t("image.unavailable"), color=theme.TEXT_DIM), "image", available=False)
        self.details = ImageDetailsPanel(on_close=lambda: self.details_dock.close(), on_reuse=self.use_settings)
        self.details_dock = SideDock(ft.Container(
            expand=True,
            margin=20,
            content=ft.Column(expand=True, controls=[
                self.header,        # all the way across
                # the results and the input at most CONTENT_MAX_WIDTH, centred on the window, like the chat
                CenteredBody(ft.Column(expand=True, controls=[self.results, self.no_image, self.prompt_bar]),
                             left=lambda: self.side_menu.content_left() + 20),
            ]),
        ), self.details, auto_open=self._auto_details)
        self.side_menu = SideMenu(self.details_dock, build=lambda: self.header.tools_menu("image"),
                                  on_shown=lambda shown: self.header.show_tools_button(not shown))
        self.controls = [self.side_menu]

    @staticmethod
    def _dropdown(options: list[tuple[str, str]], value: str, default: str, tooltip: str, width: int, on_select) -> ft.Dropdown:
        """a compact dropdown of (key, text) options, on the default if value is none of the keys"""
        keys = [key for key, _ in options]
        return ft.Dropdown(options=[ft.DropdownOption(key=key, text=text) for key, text in options],
                           value=value if value in keys else default, tooltip=tooltip, dense=True, width=width,
                           border=ft.NoInputBorder(), on_select=on_select)

    def _input_field(self, hint: str, max_lines: int, color: str | None = None, italic: bool = False) -> ft.TextField:
        """a text field of the input, same as the chat's (multiline, borderless), enter or ctrl+enter sends"""
        field = ft.TextField(
            hint_text=hint,
            multiline=True,
            min_lines=1,
            max_lines=max_lines,
            expand=True,
            border=ft.NoInputBorder(),
            text_style=ft.TextStyle(font_family="DejaVu Sans", font_family_fallback=["Noto Color Emoji"], color=color, italic=italic),
        )
        self._submit.attach(field)
        return field

    def on_go_back(self, e=None):
        self.navigator.back()

    def on_enter(self, **kwargs):
        self._active = True
        self.page.on_keyboard_event = self._submit.on_keyboard   # ctrl+enter
        Hub.register_incomming_message(self.on_incomming_message)
        self.details_dock.attach()
        if self.details_dock.is_wide and not self.details_dock.is_open:
            self.toggle_details()   # a wide window has room for them beside the images (a very wide one opened them already)
        self.side_menu.attach()     # after the dock: its resize listener is given back first
        self.page.run_task(self._load_history)
        if kwargs.get("reuse"):     # #272 from the gallery's details: its generation goes into the form
            self.use_settings(kwargs["reuse"])

    def on_leave(self):
        self._active = False
        Hub.unregister_incomming_message(self.on_incomming_message)
        self.side_menu.detach()
        self.details_dock.detach()

    def _auto_details(self):
        """#249 a very wide window: the details open by themselves"""
        self.details.visible = True
        self.details.refresh()

    def toggle_details(self):
        """the details of the selected image on the right, or closed"""
        self.details_dock.toggle_panel()
        self.details.refresh()

    def _select(self, filename: str, created_at=None):
        """the image the details are about: the last generated one, or the one whose info button was pressed"""
        self.details.select(filename, {"created_at": created_at} if created_at else None)
        self._enable_retry()    # retry generates the image in the details again, also one of the history

    def _enable_retry(self):
        if self.retry_btn.disabled:
            self.retry_btn.disabled = False
            _update(self.retry_btn)

    def _show_details(self, filename: str, created_at=None):
        """the info button on an image: select it and open the details if they are closed"""
        self._select(filename, created_at)
        if not self.details_dock.is_open:
            self.details_dock.open_panel()
            self.details.refresh()

    async def _load_history(self):
        images = await asyncio.to_thread(Hub.get_generated_images)
        if not self._active or self._loading not in self.results.controls:
            return
        if images is None:
            self._loading.content = ft.Text(t("image.load_earlier_error"), color=theme.ERROR)
            _update(self._loading)
            return
        try:
            rows = self._history_rows(images)
        except Exception as e:      # e.g. rows in a shape this page does not know: a warning, never the loader forever
            logger.error(f"failed to show generated images {repr(e)}")
            self._loading.content = ft.Text(t("image.show_earlier_error"), color=theme.ERROR)
            _update(self._loading)
            return
        # the history goes where the loading text was, in front of what was sent or arrived meanwhile
        index = self.results.controls.index(self._loading)
        self.results.controls[index:index + 1] = rows
        _update(self.results)
        last = next((item for item in reversed(images) if item.get("status", "done") == "done" and item.get("file_name")), None)
        if last is not None and self.details.file_key is None:     # one that arrived meanwhile is newer
            self._select(last["file_name"], last.get("created_at"))

    def _history_rows(self, images: list[dict]) -> list[ft.Control]:
        rows = []
        for group in self._grouped(images):
            first = group[0]
            # rows of a hub that still runs the first version have no request_id and no status: they are done images
            request_id = first.get("request_id")
            done = [i for i in group if i.get("status", "done") == "done" and i.get("file_name")]
            files = [i["file_name"] for i in done]
            # an entry that was sent or arrived while loading is already there
            if (request_id and request_id in self._requests) or any(f in self._shown for f in files):
                continue
            if request_id:
                self._requests.add(request_id)
            if any(i.get("status", "done") == "pending" for i in group):
                slot = self._pending_slot(request_id)    # the live result fills it
            elif files:
                self._shown.update(files)
                slot = self._image_slot(files, first.get("created_at"))
            else:
                slot = self._error_slot("image generation failed or was interrupted")
            rows += self._rows(first["prompt"], slot)
        return rows

    @staticmethod
    def _grouped(images: list[dict]) -> list[list[dict]]:
        """the rows of one request (a batch) together, in the order of their first row. a row without a request id is alone"""
        groups: dict[str, list[dict]] = {}
        for n, item in enumerate(images):
            groups.setdefault(item.get("request_id") or f"row {n}", []).append(item)
        return list(groups.values())

    def _rows(self, prompt: str, slot: ft.Container) -> list[ft.Control]:
        """the prompt bubble and the image slot. the bubble shows only the positive prompt, the details show the rest"""
        bubble = ChatBubble("user", prompt)
        # no answer on this page: the prompt bubble is as wide as the tool (the chat leaves 15% for the answer side), on the page's
        # background (black in the dark theme) instead of the chat's user colour
        prompt_row = ft.Container(content=bubble, **{**theme.STYLES["chat_user"], "bgcolor": theme.BACKGROUND})
        return [prompt_row, slot]

    def _image_slot(self, filenames: list[str], created_at=None) -> ft.Container:
        slot = ft.Container(alignment=ft.Alignment.CENTER)
        self._show_images(slot, filenames, created_at)
        return slot

    def _show_images(self, slot: ft.Container, filenames: list[str], created_at=None):
        # same as chat images: download into the image cache, Image shows it once the file is there
        paths = []
        for filename in filenames:
            image_path = Paths.get_image_path() / filename
            if not image_path.exists():
                Hub.download_file(f"images/{filename}", Paths.get_image_path())
            paths.append(image_path)
        # the chat's grid: one image up to its single image size, a batch as tiles in a grid; each has the info button
        slot.content = ImageGrid(paths, ft.Alignment.CENTER, on_info=lambda path: self._show_details(Path(path).name, created_at))
        self.page.run_task(self._give_up, slot, paths)

    async def _give_up(self, slot: ft.Container, image_paths: list[Path]):
        """the Image widget waits for the file forever. the hub has it already, so if no download worked
        (401 after the token ran out, 404, hub down) it will not come: warn instead of an endless loader"""
        await asyncio.sleep(IMAGE_TIMEOUT)
        if not any(path.exists() for path in image_paths):
            slot.content = self._error_slot("image could not be loaded").content
            _update(slot)

    def _pending_slot(self, request_id: str) -> ft.Container:
        slot = ft.Container(alignment=ft.Alignment.CENTER, content=_generating("generating..."))
        self._pending[request_id] = slot
        return slot

    @staticmethod
    def _error_slot(error: str) -> ft.Container:
        return ft.Container(alignment=ft.Alignment.CENTER, content=ft.Text(f"⚠ {error}", color=theme.ERROR))

    def _add(self, rows: list[ft.Control]):
        self.results.controls += rows
        _update(self.results)

    @staticmethod
    def _wand(tooltip: str, on_click) -> ft.IconButton:
        """the enhance wand of a field: the loading gif is its selected state"""
        return ft.IconButton(
            icon=ft.Icons.AUTO_FIX_HIGH,
            selected_icon=ft.Image(src=f"{ASSETS_DIR}/icons/loading.gif", width=24, height=24, fit=ft.BoxFit.CONTAIN),
            icon_size=20,
            tooltip=tooltip,
            on_click=on_click,
        )

    def _set_wand_busy(self, wand: ft.IconButton, busy: bool):
        wand.selected = busy
        wand.disabled = busy     # only while its own request runs; an empty positive prompt is simply ignored
        _update(wand)

    @staticmethod
    def _field_with_wand(field: ft.TextField, wand: ft.IconButton) -> ft.Row:
        return ft.Row(spacing=0, vertical_alignment=ft.CrossAxisAlignment.START, controls=[field, wand])

    async def _enhance_positive(self, e=None):
        """the wand of the positive field: the hub's llm rewrites the positive prompt in place"""
        await self._enhance(False)

    async def _enhance_negative(self, e=None):
        """the wand of the negative field: the hub's llm writes a negative prompt for the positive prompt, or improves the one in
        the field (the positive prompt as context)"""
        await self._enhance(True)

    async def _enhance(self, negative: bool):
        """enhances one field with the hub's enhance call, the other field is not changed. on a failure or an empty positive
        prompt the field stays as it was"""
        prompt = (self.prompt_box.value or "").strip()
        if not prompt:
            return
        wand, field = (self.negative_wand, self.negative_box) if negative else (self.positive_wand, self.prompt_box)
        self._set_wand_busy(wand, True)
        try:
            negative_text = (self.negative_box.value or "").strip() if negative else ""
            result = await asyncio.to_thread(Hub.enhance_image_prompt, prompt, negative_text)
        finally:
            self._set_wand_busy(wand, False)
        if not result:
            return  # failed, the hub logs it
        text = result[1 if negative else 0]
        if text:
            field.value = text
            _update(field)

    def send(self, e=None):
        prompt = (self.prompt_box.value or "").strip()
        if not prompt:
            return
        quality, steps = self._quality()
        if self._generate(prompt, (self.negative_box.value or "").strip(), self._resolution(), quality,
                          image_batch(self.batch_dd.value), self._seed(), steps):
            self.prompt_box.value = ""
            self.negative_box.value = ""
            _update(self.prompt_box)
            _update(self.negative_box)

    @staticmethod
    def _choose(dropdown: ft.Dropdown, presets: list[tuple[str, str]], key: str, text: str):
        """#272 selects key. a key that is no preset (a reused custom size or step count) is a dynamic extra option at the
        end, which replaces an earlier custom one; a preset drops it"""
        options = presets + ([] if key in dict(presets) else [(key, text)])
        dropdown.options = [ft.DropdownOption(key=k, text=t) for k, t in options]
        dropdown.value = key

    def _resolution(self) -> tuple[int, int]:
        """the chosen (width, height): a preset's, or a custom option's own "W×H"""
        value = self.resolution_dd.value
        if value in IMAGE_RESOLUTIONS:
            return IMAGE_RESOLUTIONS[value]
        width, _, height = (value or "").partition("\u00d7")
        return image_resolution(width, height)

    def _quality(self) -> tuple[str | None, int | None]:
        """(quality preset, exact steps) of the choice: a preset and None, or None and the steps of a custom option"""
        value = self.quality_dd.value
        if value in IMAGE_QUALITIES:
            return value, None
        return None, exact_steps(value)

    def _on_resolution(self, e=None):
        if e is not None and self.resolution_dd.value in IMAGE_RESOLUTIONS:   # the user picked a preset: the custom option goes
            self._choose(self.resolution_dd, self._resolution_options, self.resolution_dd.value, "")
        if self.resolution_dd.value in IMAGE_RESOLUTIONS:   # custom values are not kept
            RueckgratConfig().image_resolution = self.resolution_dd.value

    def _on_quality(self, e=None):
        if e is not None and self.quality_dd.value in IMAGE_QUALITIES:
            self._choose(self.quality_dd, self._quality_options, self.quality_dd.value, "")
        if self.quality_dd.value in IMAGE_QUALITIES:
            RueckgratConfig().image_quality = self.quality_dd.value

    def _on_batch(self, e=None):
        RueckgratConfig().image_batch = self.batch_dd.value

    def _seed(self) -> int | None:
        """the seed to send: the one in the seed field while it is locked, else none (the hub picks a random one)"""
        return image_seed(self.seed_box.value) if self.seed_lock.selected else None

    def _lock_seed(self, locked: bool):
        self.seed_lock.selected = locked
        RueckgratConfig().image_seed_lock = locked
        _update(self.seed_lock)

    def _on_seed_lock(self, e=None):
        self._lock_seed(not self.seed_lock.selected)

    def _on_seed_change(self, e=None):
        if self.seed_box.value and not self.seed_lock.selected:     # a seed typed in is meant to be used
            self._lock_seed(True)

    def _use_size(self, size: tuple[int, int]):
        """the resolution choice of a size: its preset, else a custom option "W×H" (not kept in the config)"""
        key = next((k for k, preset in IMAGE_RESOLUTIONS.items() if preset == size), resolution_text(*size))
        self._choose(self.resolution_dd, self._resolution_options, key, key)
        self._on_resolution()

    def _use_steps(self, steps):
        """the quality choice of a step count: its preset, else a custom option "Custom (n steps)". none: Normal"""
        steps = exact_steps(steps)
        preset = next((k for k, value in IMAGE_QUALITIES.items() if value == steps), None)
        if preset is not None or steps is None:
            self._choose(self.quality_dd, self._quality_options, preset or DEFAULT_IMAGE_QUALITY, "")
        else:
            self._choose(self.quality_dd, self._quality_options, str(steps), f"Custom ({steps} steps)")
        self._on_quality()

    def use_settings(self, generation: dict):
        """#272 the generation of an image (its details, also from the gallery) into the form, to generate it again: the
        positive prompt, the negative prompt (empty if it was the hub's default), the exact resolution and steps (a preset or a
        custom option) and the seed, locked so the image is reproduced. the batch is left as it is, nothing is sent"""
        self.prompt_box.value = (generation.get("positive_prompt") or "").strip()
        negative_prompt = (generation.get("negative_prompt") or "").strip()
        self.negative_box.value = "" if negative_prompt == DEFAULT_NEGATIVE else negative_prompt
        self._use_size(image_resolution(generation.get("width"), generation.get("height")))
        self._use_steps(generation.get("steps"))
        seed = image_seed(generation.get("seed"))
        if seed is not None:
            self.seed_box.value = str(seed)
            self._lock_seed(True)
        for control in (self.prompt_box, self.negative_box, self.resolution_dd, self.quality_dd, self.seed_box):
            _update(control)

    async def retry(self, e=None):
        """generates the image shown in the details again, one image: its prompt, negative prompt, resolution and quality
        (its generation info on the hub), else the last request of this visit. the hub picks a new seed: a new image,
        unless the seed is locked"""
        prompt, negative_prompt, size, quality, steps = "", "", None, None, None
        file_key = self.details.file_key
        if file_key:
            generation = await asyncio.to_thread(Hub.get_image_generation, file_key) or {}
            prompt = (generation.get("positive_prompt") or "").strip()
            negative_prompt = (generation.get("negative_prompt") or "").strip()
            size = image_resolution(generation.get("width"), generation.get("height")) if generation.get("width") else None
            steps = exact_steps(generation.get("steps"))
        if not prompt and self._last is not None:
            prompt, negative_prompt, size, quality, steps = self._last
        if prompt:
            self._generate(prompt, negative_prompt, size or self._resolution(), quality, 1, self._seed(), steps)

    def _generate(self, prompt: str, negative_prompt: str, size: tuple, quality: str | None, batch: int, seed: int | None,
                  steps: int | None = None) -> bool:
        """asks the hub for batch images and shows their pending slot. False if it could not be sent"""
        request_id = uuid.uuid4().hex
        width, height = size
        if not Hub.generate_image(prompt, request_id, negative_prompt, width, height, quality, batch, seed, steps=steps):
            return False  # not connected, the connection banner shows it
        self._last = (prompt, negative_prompt, (width, height), quality, steps)
        self._enable_retry()
        self._requests.add(request_id)
        self._add(self._rows(prompt, self._pending_slot(request_id)))
        return True

    def on_incomming_message(self, message: dict):
        if "generated_image" not in message:
            return
        generated = message["generated_image"]
        # the images of the request (one per seed), a hub that still makes one has only filename
        images = generated.get("images") or ([{"filename": generated["filename"]}] if generated.get("filename") else [])
        filenames = [image["filename"] for image in images]
        if filenames and all(filename in self._shown for filename in filenames):
            return
        slot = self._pending.pop(generated.get("request_id"), None)
        self._requests.add(generated.get("request_id"))
        # a result nobody on this page asked for (earlier visit of this page, another device): the hub stored it, show it here too
        new_entry = slot is None
        if new_entry:
            slot = ft.Container(alignment=ft.Alignment.CENTER)
        if filenames:
            self._shown.update(filenames)
            self._show_images(slot, filenames)
            self._select(filenames[0])      # the last generated one now
        else:
            slot.content = self._error_slot(generated.get("error", "image generation failed")).content
        if new_entry:
            self._add(self._rows(generated.get("prompt", ""), slot))
        else:
            _update(slot)
