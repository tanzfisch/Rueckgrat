"""#286 the Credits and Licenses settings of chat and the surveillance app: CREDITS.md and THIRD_PARTY_LICENSES.md"""
import os
from pathlib import Path
import flet as ft
from ..common.i18n import t

from rueckgrat_client.ui import theme
from rueckgrat_client.common import Utils

# Credits and Licenses show files from the project root. a source checkout reads them there,
# the packaged app from assets/, where the build scripts copy them before flet build
ASSETS_DIR = os.getenv("FLET_ASSETS_DIR") or "assets"
_HERE = Path(__file__).resolve()
REPO_ROOT = _HERE.parents[4] if len(_HERE.parents) > 4 else None   # client_common/rueckgrat_client/ui/doc_settings_page.py -> project root


class DocSettingsPage(ft.Column):
    """a markdown file from the project root, e.g. CREDITS.md (with {version}) or THIRD_PARTY_LICENSES.md"""
    def __init__(self, file_name: str):
        super().__init__(expand=True, scroll=ft.ScrollMode.AUTO, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        text = self._read_doc(file_name)
        if not text:
            self.controls = [ft.Text(t("common.file_not_found", file=file_name), color=theme.TEXT_DIM, size=12)]
            return
        self.controls = [
            ft.Markdown(
                value=text.replace("{version}", self.release_version()),
                selectable=True,
                extension_set=ft.MarkdownExtensionSet.GITHUB_WEB,   # includes tables
                on_tap_link=self._open_link,
                md_style_sheet=theme.MARKDOWN_STYLE,
            ),
        ]

    async def _open_link(self, e):
        if e.data:
            await ft.UrlLauncher().launch_url(e.data)


    @staticmethod
    def _read_doc(name: str) -> str:
        for folder in (REPO_ROOT, Path(ASSETS_DIR)):
            if folder and (folder / name).is_file():
                return (folder / name).read_text(encoding="utf-8")
        return ""

    @staticmethod
    def release_version() -> str:
        """the newest release, from the changelog.md next to the docs"""
        return Utils.release_version(REPO_ROOT, Path(ASSETS_DIR))
