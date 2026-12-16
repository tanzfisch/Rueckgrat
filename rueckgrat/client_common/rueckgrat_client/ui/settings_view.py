"""#286 the settings of chat and the surveillance app: the sections on the left, the chosen one on the right"""
import flet as ft

from rueckgrat_client.ui import theme

from rueckgrat_client.ui.row_selector import RowSelector


class SettingsView(ft.Container):
    """header (the app's own, with its back button) above a column of section buttons and the chosen section's page.
    pages: section name -> its page, in the order of the buttons"""

    def __init__(self, header: ft.Control, pages: dict, tab: str | None = None, **kwargs):
        """tab: the section shown first, None: the first one. set before the view is on the page, so it is not updated"""
        self._pages = pages
        tabs = list(pages)
        self._content_slot = ft.Container(content=pages[tabs[0]], expand=True)
        self._page_selector = RowSelector(tabs, True, 1)
        self._page_selector.on_selection_changed = self._page_changed
        self._page_selector.select(tab if tab in pages else tabs[0])
        if tab in pages:
            self._content_slot.content = pages[tab]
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

    def select(self, tab: str):
        """opens a section, e.g. the one the settings were left on"""
        if tab in self._pages:
            self._page_selector.select(tab)
            self._page_changed(tab)

    def _page_changed(self, page_name: str):
        self._content_slot.content = self._pages[page_name]
        self._content_slot.update()
