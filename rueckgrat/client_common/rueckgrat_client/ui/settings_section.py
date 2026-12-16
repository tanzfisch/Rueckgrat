"""#286 a titled section of a settings page, shared by chat and the surveillance app"""
import flet as ft

from rueckgrat_client.ui import theme


class SettingsSection(ft.Column):
    """a heading (the style of the contact profile page's sections) and the section's controls"""

    def __init__(self, title: str, *controls):
        heading = ft.Text(title, style=theme.STYLES["section_heading"])
        super().__init__([heading, *controls], spacing=theme.scaled(10), horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
