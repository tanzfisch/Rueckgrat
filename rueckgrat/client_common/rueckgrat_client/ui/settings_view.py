"""#286 the settings of chat and the surveillance app: the sections on the left, the chosen one on the right"""
import inspect
import flet as ft

from rueckgrat_client.common import get_logger
from rueckgrat_client.common.i18n import t
from rueckgrat_client.ui import theme
from rueckgrat_client.ui.app_dialog import AppDialog
from rueckgrat_client.ui.row_selector import RowSelector

logger = get_logger()


class SettingsView(ft.Container):
    """header (the app's own, with its back button) above a column of section buttons and the chosen section's page.
    pages: section name -> its page, in the order of the buttons"""

    def __init__(self, header: ft.Control, pages: dict, tab: str | None = None,
                 labels: dict[str, str] | None = None, **kwargs):
        """tab: the section shown first, None: the first one. set before the view is on the page, so it is not updated"""
        self._pages = pages
        tabs = list(pages)
        initial_tab = tab if tab in pages else tabs[0]
        self._current_tab = initial_tab
        self._content_slot = ft.Container(content=pages[initial_tab], expand=True)
        self._page_selector = RowSelector(tabs, True, 1, labels=labels)
        self._page_selector.on_selection_changed = self._page_changed
        self._page_selector.select(initial_tab)
        super().__init__(
            padding=theme.scaled(20),
            expand=True,
            content=ft.Column(
                expand=True,
                controls=[
                    header,
                    ft.Row(
                        expand=True,
                        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                        controls=[
                            ft.Container(
                                width=theme.scaled(120),   # fits "Preferences"
                                content=ft.Column(
                                    controls=[
                                        self._page_selector,
                                        ft.Container(expand=True),
                                    ]
                                ),
                            ),
                            self._content_slot,
                        ],
                    ),
                ],
            ),
            **kwargs,
        )

    def pages(self) -> dict:
        return self._pages

    def current_tab(self) -> str:
        return self._current_tab

    def current_page_control(self):
        return self._pages[self._current_tab]

    def has_unsaved_changes(self) -> bool:
        current = self.current_page_control()
        check = getattr(current, "has_unsaved_changes", None)
        return bool(check()) if callable(check) else False

    def select(self, tab: str):
        """opens a section, e.g. the one the settings were left on"""
        if tab in self._pages:
            self._page_selector.select(tab)
            self._page_changed(tab)

    def confirm_leave(self, on_leave, target_tab: str | None = None):
        """runs on_leave immediately when the active settings page is clean, else warns and lets the user
        save, discard, or cancel"""
        if not self.has_unsaved_changes():
            self._invoke(on_leave)
            return
        page = self._current_page()
        if page is None or not hasattr(page, "show_dialog"):
            logger.warning("SettingsView: no page, can not show unsaved changes dialog")
            return
        page.show_dialog(self._build_unsaved_dialog(page, on_leave, target_tab))

    def _current_page(self):
        try:
            return self.page
        except RuntimeError:
            return None

    def _invoke(self, action):
        if inspect.iscoroutinefunction(action):
            page = self._current_page()
            if page is not None and hasattr(page, "run_task"):
                page.run_task(action)
            return
        result = action()
        if inspect.isawaitable(result):
            page = self._current_page()
            if page is not None and hasattr(page, "run_task"):
                page.run_task(lambda: result)

    def _build_unsaved_dialog(self, page: ft.Page, on_leave, target_tab: str | None = None) -> AppDialog:
        current = self.current_page_control()

        def close():
            if hasattr(page, "pop_dialog"):
                page.pop_dialog()

        def on_cancel(e=None):
            close()

        def on_discard(e=None):
            close()
            discard = getattr(current, "discard_changes", None)
            if callable(discard):
                discard()
            self._invoke(on_leave)

        def on_save(e=None):
            close()
            save_before_leave = getattr(current, "save_before_leave", None)
            if callable(save_before_leave):
                saved = save_before_leave(target_tab)
            else:
                save = getattr(current, "save", None)
                saved = bool(save()) if callable(save) else True
            if saved:
                self._invoke(on_leave)

        return AppDialog(
            fit_width=False,
            modal=False,
            title=ft.Text(t("settings.unsaved.title")),
            content=ft.Text(t("settings.unsaved.message"), no_wrap=False),
            actions=[
                ft.TextButton(t("common.cancel"), on_click=on_cancel, style=theme.STYLES["button"]["style"]),
                ft.TextButton(t("common.discard"), on_click=on_discard, style=theme.STYLES["button"]["style"]),
                ft.TextButton(t("common.save"), on_click=on_save, style=theme.STYLES["button"]["style"]),
            ],
            actions_alignment=ft.MainAxisAlignment.END,
        )

    def _switch_to(self, page_name: str):
        self._current_tab = page_name
        self._page_selector.select(page_name)
        self._content_slot.content = self._pages[page_name]
        if self._current_page() is not None:
            try:
                self._content_slot.update()
            except RuntimeError:
                pass

    def _page_changed(self, page_name: str):
        if page_name == self._current_tab:
            return
        if self.has_unsaved_changes():
            self._page_selector.select(self._current_tab)
            self.confirm_leave(lambda: self._switch_to(page_name), target_tab=page_name)
            return
        self._switch_to(page_name)
