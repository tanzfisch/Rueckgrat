"""Entry point for the Rückgrat desktop application (#311)."""

import argparse
from pathlib import Path

import flet as ft

from rueckgrat_client.common import get_logger, set_log_level
from rueckgrat_client.ui import theme

from app.model.install_config import InstallConfig
from app.model.model_registry import ModelRegistry
from app.ui.config_editor_view import ConfigEditorView
from app.ui.rueckgrat_tabs_view import RueckgratTabsView

logger = get_logger()


class RueckgratApp:
    """#311 Rückgrat desktop application — Step 1: installation configuration editor for install.sh -c."""

    def __init__(self, page: ft.Page, initial_file: Path | None = None):
        self._page = page
        self._theme_mode = theme.DARK
        self._registry = ModelRegistry.load()

        page.title = "Rückgrat"
        page.padding = 0
        page.window.width = 1180
        page.window.height = 820
        page.window.min_width = 860
        page.window.min_height = 600
        icon_path = Path(__file__).resolve().parents[1] / "assets" / "icon.png"
        if icon_path.is_file():
            page.window.icon = str(icon_path)

        theme.apply_theme(page, self._theme_mode, 1.0)

        config: InstallConfig
        loaded_path: Path | None = None
        if initial_file is not None and initial_file.is_file():
            try:
                config = InstallConfig.load_file(initial_file, self._registry)
                loaded_path = initial_file
            except (OSError, ValueError) as ex:
                logger.warning("Failed to load initial config %s: %s", initial_file, ex)
                config = InstallConfig.create_starter(self._registry)
        else:
            config = InstallConfig.create_starter(self._registry)

        self._view = RueckgratTabsView(ConfigEditorView(
            config=config,
            registry=self._registry,
            on_toggle_theme=self._toggle_theme,
            initial_path=loaded_path,
        ))
        page.controls = [self._view]
        page.update()

    def _toggle_theme(self) -> None:
        self._theme_mode = theme.LIGHT if self._theme_mode == theme.DARK else theme.DARK
        theme.apply_theme(self._page, self._theme_mode, 1.0)
        self._view.rebuild_for_theme()
        self._page.update()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rückgrat installation configuration editor")
    parser.add_argument("config", nargs="?", default=None, help="Optional path to an existing JSON configuration file")
    parser.add_argument("--logfile", default=None, help="Optional log file path")
    parser.add_argument("--loglevel", default="INFO", help="Log level (DEBUG, INFO, WARNING, ERROR)")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    set_log_level(args.loglevel)
    initial_file = Path(args.config).expanduser().resolve() if args.config else None
    assets_dir = str(Path(__file__).resolve().parents[1] / "assets")

    def flet_main(page: ft.Page) -> None:
        RueckgratApp(page, initial_file=initial_file)

    ft.run(flet_main, assets_dir=assets_dir)


if __name__ == "__main__":
    main()
