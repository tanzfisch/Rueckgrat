"""the preview or play button of a file chip (FileCard) and of a file in the files panel: audio opens in AudioPlayer
(and toggles pause if that file is already open), an image in ImageOverlay (the same viewer as a generated image), a
pdf in the system's pdf viewer (on the desktop; the web and android save it), anything else in TextPreview."""
import asyncio
import hashlib
import posixpath
import tempfile
from pathlib import Path
import flet as ft
from app.ui import theme
from rueckgrat_client.common.i18n import t
from .message_box import MessageBox
from .audio_player import AudioPlayer, is_audio
from .image_overlay import ImageOverlay, is_image
from .text_preview import TextPreview

from rueckgrat_client.common import get_logger
logger = get_logger()


def is_pdf(name: str) -> bool:
    """a pdf by its name, any case"""
    return name.lower().endswith(".pdf")


class FileOpenButton(ft.IconButton):
    def __init__(self, name: str, size: int, fetch, label: str | None = None):
        """name: the path or file name used to detect audio or an image and to identify the open player.
        label: shown in the tooltip, the basename of name if omitted.
        fetch(): the file's bytes or None, run in a thread when it is opened."""
        self._name = name
        self._size = size
        self._fetch = fetch
        self._label = label if label is not None else posixpath.basename(name)
        audio = self.is_audio()
        pdf = self.is_pdf()
        super().__init__(icon=ft.Icons.PLAY_ARROW if audio else ft.Icons.OPEN_IN_NEW if pdf else ft.Icons.VISIBILITY_OUTLINED,
                         icon_color=theme.TEXT, icon_size=18,
                         tooltip=f"{'Play' if audio else 'Open' if pdf else 'Preview'} {self._label}",
                         on_click=lambda e: self.page.run_task(self.open))

    def is_audio(self) -> bool:
        """AudioPlayer can play this file (the name's or the label's extension)"""
        return is_audio(self._name) or is_audio(self._label)

    def is_image(self) -> bool:
        """ImageOverlay can show this file (the name's or the label's extension)"""
        return is_image(self._name) or is_image(self._label)

    def is_pdf(self) -> bool:
        """a pdf: it opens in the system's pdf viewer (the name's or the label's extension)"""
        return is_pdf(self._name) or is_pdf(self._label)

    def get_name(self) -> str:
        return self._name

    def get_label(self) -> str:
        return self._label

    async def open(self) -> None:
        """plays an audio file (AudioPlayer.play: toggle if this file is already open), shows an image in
        ImageOverlay, else previews the text"""
        if self.is_audio():
            await AudioPlayer.play(self.page, self._name, self._size, self._fetch)
        elif self.is_image():
            await ImageOverlay.open_fetched(self.page, self._name, self._size, self._fetch)
        elif self.is_pdf():
            await self._open_pdf()
        else:
            await TextPreview.open(self.page, self._name, self._size, self._fetch)

    def _temp_path(self, data: bytes) -> Path:
        """where the pdf is written for the viewer: the temp folder, its label behind a hash of its bytes, so a second
        open of the same file reuses it and another file never replaces one that is open"""
        digest = hashlib.sha256(data).hexdigest()[:12]
        name = "".join(c if c.isalnum() or c in "._-" else "_" for c in self._label) or "file.pdf"
        return Path(tempfile.gettempdir()) / f"rueckgrat_{digest}_{name}"

    async def _open_pdf(self) -> None:
        """on the desktop the pdf goes to a temp file the system's default pdf viewer opens (a file url through the
        same url launcher as links: xdg-open on linux, the shell's default app on windows and macos). the web and
        android have no viewer for a local file: they save it"""
        data = await asyncio.to_thread(self._fetch)
        if data is None:
            MessageBox.error(self.page, t("files.fetch_error", name=self._label))
            return
        try:
            if self.page.web or self.page.platform.is_mobile():
                await ft.FilePicker().save_file(dialog_title="Save file", file_name=self._label, src_bytes=data)
                return
            path = self._temp_path(data)
            await asyncio.to_thread(path.write_bytes, data)
            await ft.UrlLauncher().launch_url(path.as_uri())
        except Exception as e:
            logger.error(f"opening {self._label} failed: {repr(e)}")
            MessageBox.error(self.page, t("files.open_error", name=self._label))
