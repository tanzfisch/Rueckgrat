"""#311 the top-level tabs of the Rückgrat application."""

import flet as ft

from app.ui.config_editor_view import ConfigEditorView


class RueckgratTabsView(ft.Column):
    """The top-level tab bar and the page of the selected tab.

    Each tab is a label and its content control, in order. "Installation" is the first tab and holds the installation
    configuration editor. Later areas of Rückgrat are added with add_tab().
    """

    INSTALLATION = "Installation"

    def __init__(self, installation_editor: ConfigEditorView):
        self._installation_editor = installation_editor
        self._tab_entries: list[tuple[str, ft.Control]] = [(self.INSTALLATION, installation_editor)]
        super().__init__(spacing=0, expand=True)
        self._build_layout()

    def get_installation_editor(self) -> ConfigEditorView:
        return self._installation_editor

    def add_tab(self, label: str, content: ft.Control) -> None:
        """Adds a top-level tab after the existing ones."""
        self._tab_entries.append((label, content))
        self._build_layout()

    def get_tab_labels(self) -> list[str]:
        return [label for label, _ in self._tab_entries]

    def rebuild_for_theme(self) -> None:
        """Rebuilds the tabs and their contents after a dark/light theme switch."""
        for _, content in self._tab_entries:
            rebuild = getattr(content, "rebuild_for_theme", None)
            if callable(rebuild):
                rebuild()
        self._build_layout()
        if self.page is not None:
            self.update()

    def _build_layout(self) -> None:
        # same tab style as the camera categories dialog (Flet 1.0 Tabs with TabBar and TabBarView)
        tabs = ft.Tabs(
            length=len(self._tab_entries), selected_index=0, expand=True,
            content=ft.Column(expand=True, spacing=0, controls=[
                ft.TabBar(tabs=[ft.Tab(label=label) for label, _ in self._tab_entries]),
                ft.TabBarView(expand=True, controls=[content for _, content in self._tab_entries]),
            ]),
        )
        self.controls = [tabs]
