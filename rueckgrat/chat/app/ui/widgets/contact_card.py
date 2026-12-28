import flet as ft
from app.ui import theme
from app.utils import Contact, Paths
from app.ui.widgets.image import Image

from rueckgrat_client.common import get_logger
logger = get_logger()


class ContactCard(ft.Container):
    IMAGE = 150
    IMAGE_WRAP = 96         # #249 smaller, in the menu on the left
    IMAGE_MIN = 64          # the smallest image on a very narrow screen
    TEXT_MIN = 130          # the text beside the image keeps this much (at text size 100%), so words do not break
    # beside the text on the contacts page: the page's margins (20 each side), the list's padding (8 each side), the row's
    # spacing (10), the info / edit / delete buttons (40) and the gap between image and text
    BESIDE_TEXT = 2 * 20 + 2 * 8 + 10 + 40
    GAP = 12
    TEXT_SPACING = 4
    PADDING_WRAP = 10       # #249 the text and the image clear of the frame's rounded corners

    @classmethod
    def image_size(cls, page_width: float | None) -> int:
        """the image of a card on the contacts page: IMAGE, smaller on a narrow screen so the text beside it keeps
        TEXT_MIN (more at a bigger text size), at least IMAGE_MIN. IMAGE while the width is unknown"""
        if not page_width:
            return cls.IMAGE
        room = page_width - cls.BESIDE_TEXT - cls.GAP - cls.TEXT_MIN * theme.SIZE_FACTOR
        return int(max(cls.IMAGE_MIN, min(cls.IMAGE, room)))

    def __init__(self, contact: Contact, on_clicked=None, wrap: bool = False, image_size: int | None = None, **kwargs):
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

        image_size = self.IMAGE_WRAP if wrap else (image_size or self.IMAGE)
        self._image_size = image_size
        self._profile_image = Image(
            image_path=profile_image_path,
            size=[image_size, image_size]
        ) if profile_image_path else ft.Image(src=theme.profile_placeholder(self.contact.get_gender()),
                                              width=image_size, height=image_size, fit=ft.BoxFit.CONTAIN)
        profile_image = self._profile_image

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

    def set_image_size(self, size: int) -> bool:
        """the window's width changed: the image to size (image_size), True if it changed. the menu's wrap cards keep theirs"""
        if self._wrap or size == self._image_size:
            return False
        self._image_size = size
        image = self._profile_image
        image.width = image.height = size
        if isinstance(image, Image):     # its stack and photo have the size too
            image.stack.width = image.stack.height = size
            image.photo.width = image.photo.height = size
        return True

    def _on_click(self, e):
        if self.on_clicked:
            self.on_clicked(self.contact.get_id())
