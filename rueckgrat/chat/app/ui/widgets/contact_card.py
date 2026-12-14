import flet as ft
from app.ui import theme
from app.utils import Contact, Paths
from app.ui.widgets.image import Image

from rueckgrat_client.common import get_logger
logger = get_logger()


class ContactCard(ft.Container):
    IMAGE = 150
    IMAGE_WRAP = 96         # #249 smaller, in the menu on the left
    GAP = 12
    TEXT_SPACING = 4
    PADDING_WRAP = 10       # #249 the text and the image clear of the frame's rounded corners

    def __init__(self, contact: Contact, on_clicked=None, wrap: bool = False, **kwargs):
        """the contact's image, name, role and persona. wrap (#249, the contacts menu on the left of the conversations
        page): the image is smaller and on the right, the text is left of it and under it (name and role beside it, the
        persona under both)"""
        self.contact = contact
        self.on_clicked = on_clicked
        self._wrap = wrap

        profile_image_name = self.contact.get_latest_profile_image_name()
        profile_image_path = (
            str(Paths.get_image_path() / profile_image_name)
            if profile_image_name
            else ""
        )

        image_size = self.IMAGE_WRAP if wrap else self.IMAGE
        profile_image = Image(
            image_path=profile_image_path,
            size=[image_size, image_size]
        ) if profile_image_path else ft.Image(src=theme.profile_placeholder(self.contact.get_gender()),
                                              width=image_size, height=image_size, fit=ft.BoxFit.CONTAIN)

        name = ft.Text(self.contact.get_name())
        role = ft.Text(self.contact.get_role())
        persona = ft.Text(self.contact.get_persona())

        if not wrap:
            super().__init__(
                content=ft.Row([profile_image, ft.Column(
                    [name, role, persona],
                    spacing=self.TEXT_SPACING,
                    expand=True,
                    tight=True,                    
                )], spacing=self.GAP, vertical_alignment=ft.CrossAxisAlignment.START),
                data={"id": "contact_card"},
                ink=True,
                on_click=self._on_click,
                **kwargs,
            )
            return

        # the text left of the image and under it: name and role beside it, the persona under both at the card's width
        self._beside = ft.Column([name, role], spacing=self.TEXT_SPACING, expand=True, tight=True)
        self._below = persona
        persona.visible = bool(self.contact.get_persona())
        super().__init__(
            content=ft.Column([
                ft.Row([self._beside, profile_image], spacing=self.GAP, vertical_alignment=ft.CrossAxisAlignment.START),
                self._below,
            ], spacing=self.TEXT_SPACING, tight=True),
            padding=self.PADDING_WRAP,
            data={"id": "contact_card"},
            ink=True,
            on_click=self._on_click,
            **kwargs,
        )

    def _on_click(self, e):
        if self.on_clicked:
            self.on_clicked(self.contact.get_id())
