"""Validation summary, masked JSON preview, and install.sh command panel."""

from pathlib import Path
from typing import Callable

import flet as ft

from rueckgrat_client.ui import theme
from rueckgrat_client.ui.copy_button import CopyButton
from rueckgrat_client.ui.settings_section import SettingsSection

from app.model.install_config import InstallConfig
from app.model.model_registry import ModelRegistry


class SummaryPanel(ft.Column):
    """Displays validation results, the install.sh -c command, and a secrets-masked JSON preview."""

    def __init__(
        self,
        config: InstallConfig,
        registry: ModelRegistry,
        current_path: Path | None,
        on_save: Callable[[], None],
        on_save_as: Callable[[], None],
    ):
        self._config = config
        self._registry = registry
        self._current_path = current_path
        self._on_save = on_save
        self._on_save_as = on_save_as
        super().__init__(spacing=16, expand=True, scroll=ft.ScrollMode.AUTO)
        self._rebuild()

    def _card(self, *controls: ft.Control) -> ft.Container:
        return ft.Container(
            content=ft.Column(list(controls), spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
            bgcolor=theme.SURFACE,
            border_radius=12,
            padding=16,
        )

    def _rebuild(self) -> None:
        issues = self._config.validate(self._registry)
        errors = [i for i in issues if i.is_error()]
        warnings = [i for i in issues if i.is_warning()]

        cmd = InstallConfig.install_command(self._current_path)
        cmd_box = ft.Container(
            content=ft.Row(
                [
                    ft.Text(cmd, font_family="monospace", selectable=True, expand=True),
                    CopyButton(cmd, tooltip="Copy install command"),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=theme.SURFACE_2,
            border_radius=8,
            padding=ft.Padding(left=12, top=8, right=8, bottom=8),
        )
        hint_text = (
            f"Saved file: {self._current_path}"
            if self._current_path is not None
            else "Save this configuration to a JSON file, then run the command below from the Rückgrat repository root."
        )
        install_section = self._card(
            SettingsSection(
                "Install Command",
                ft.Text(hint_text, color=theme.TEXT_LABEL),
                cmd_box,
                ft.Row(
                    [
                        ft.FilledButton("Save", icon=ft.Icons.SAVE_OUTLINED, on_click=lambda e: self._on_save()),
                        ft.OutlinedButton("Save As...", icon=ft.Icons.SAVE_AS_OUTLINED, on_click=lambda e: self._on_save_as()),
                    ],
                    spacing=10,
                ),
            )
        )

        # Validation section
        val_controls: list[ft.Control] = []
        if not issues:
            val_controls.append(
                ft.Row(
                    [
                        ft.Icon(ft.Icons.CHECK_CIRCLE_OUTLINE, color=theme.TEAL_BRIGHT),
                        ft.Text("Configuration is valid with no warnings."),
                    ],
                    spacing=8,
                )
            )
        else:
            val_controls.append(
                ft.Text(
                    f"{len(errors)} error(s), {len(warnings)} warning(s)",
                    weight=ft.FontWeight.W_600,
                    color=theme.ERROR if errors else theme.WARNING,
                )
            )
            for issue in issues:
                icon = ft.Icons.ERROR_OUTLINE if issue.is_error() else ft.Icons.WARNING_AMBER_OUTLINED
                color = theme.ERROR if issue.is_error() else theme.WARNING
                val_controls.append(
                    ft.Row(
                        [
                            ft.Icon(icon, color=color, size=18),
                            ft.Text(issue.format_line(), expand=True),
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    )
                )
        validation_section = self._card(SettingsSection("Validation", *val_controls))

        # Masked JSON preview
        preview_json = self._config.to_json(mask_secrets=True)
        preview_section = self._card(
            SettingsSection(
                "JSON Preview (secrets masked)",
                ft.Container(
                    content=ft.Text(preview_json, font_family="monospace", selectable=True, size=theme.scaled(12)),
                    bgcolor=theme.SURFACE_2,
                    border_radius=8,
                    padding=12,
                ),
            )
        )

        self.controls = [install_section, validation_section, preview_section]
