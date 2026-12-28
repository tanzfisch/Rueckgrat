"""small phone screens with large text: the chat header keeps its menu button on screen (the contact's name ends in an
ellipsis, the page's buttons scroll sideways), the contacts page's cards get a smaller image so the text beside it has
room. small tests of the parts, no window: the page a control would be on is a stand-in"""
from types import SimpleNamespace

import flet as ft
import pytest

from app.ui import theme
from app.utils import Hub, Contact
from app.ui.widgets import ContactCard, Header
from app.ui.contacts_page import ContactsPage, ContactList


class Navigator:
    def __call__(self, page_name, **kwargs):
        pass

    def back(self):
        return True


def _contact(image: str | None = None) -> Contact:
    return Contact({"id": 1, "name": "Vertebra", "role": "Personal Assistant", "personality": "helpful, positive",
                    "images": [image] if image else []})


########### the header
def test_header_contact_name_gives_way_to_the_buttons(monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "token")
    files_btn = ft.IconButton(icon=ft.Icons.FOLDER_OPEN, width=40, height=40)
    header = Header(Navigator(), actions=[files_btn])
    chip = header.controls[1]                               # back, the contact, its buttons, tools, menu
    assert isinstance(chip, ft.GestureDetector) and chip.expand
    assert chip.content.controls == [header.profile_label, header.contact_name]
    assert header.contact_name.expand and header.contact_name.max_lines == 1
    assert header.contact_name.overflow == ft.TextOverflow.ELLIPSIS
    assert not any(isinstance(c, ft.Container) and c.expand for c in header.controls)   # the contact takes the free room
    actions = header.controls[2]
    assert isinstance(actions, ft.Row) and actions.controls == [files_btn]
    assert actions.scroll == ft.ScrollMode.AUTO and actions.expand_loose and actions.expand == 1 and actions.alignment == ft.MainAxisAlignment.END
    assert header.controls[-1] is header.menu_btn and header.controls[-2] is header._tools_btn


def test_header_without_contact_keeps_its_buttons_at_the_right(monkeypatch):
    monkeypatch.setattr(Hub, "access_token", "token")
    header = Header(Navigator(), selected_contact=False, back_button=False)
    assert isinstance(header.controls[0], ft.Container) and header.controls[0].expand     # the spacer
    assert header.controls[1:] == [header._tools_btn, header.menu_btn]

    buttons = [ft.IconButton(icon=ft.Icons.ADD) for _ in range(6)]
    busy = Header(Navigator(), selected_contact=False, actions=buttons)
    assert busy.controls[0] is busy.back_btn
    assert isinstance(busy.controls[1], ft.Container) and busy.controls[1].expand
    assert busy.controls[2].controls == buttons and busy.controls[2].scroll == ft.ScrollMode.AUTO
    assert busy.controls[-1] is busy.menu_btn


########### the contact card's image
def test_contact_card_image_shrinks_on_narrow_screens(monkeypatch):
    monkeypatch.setattr(theme, "SIZE_FACTOR", 1.0)
    assert ContactCard.image_size(None) == ContactCard.IMAGE == 150          # unknown width: as before
    assert ContactCard.image_size(1280) == 150                               # desktop
    assert ContactCard.image_size(412) == 150                                # a regular phone
    narrow = ContactCard.image_size(360)
    very_narrow = ContactCard.image_size(320)
    assert ContactCard.IMAGE_MIN <= very_narrow <= narrow < 150
    # the text beside the image keeps TEXT_MIN while the image is not at its minimum
    for width in (320, 340, 360, 390):
        size = ContactCard.image_size(width)
        text = width - ContactCard.BESIDE_TEXT - ContactCard.GAP - size
        assert text >= ContactCard.TEXT_MIN or size == ContactCard.IMAGE_MIN
    assert ContactCard.image_size(200) == ContactCard.IMAGE_MIN


def test_contact_card_image_shrinks_more_for_bigger_text(monkeypatch):
    monkeypatch.setattr(theme, "SIZE_FACTOR", 1.0)
    normal = ContactCard.image_size(400)
    monkeypatch.setattr(theme, "SIZE_FACTOR", 1.2)
    assert ContactCard.image_size(400) < normal
    assert ContactCard.image_size(1280) == 150


def test_contact_card_image_size_changes_the_image(tmp_path, monkeypatch):
    placeholder = ContactCard(_contact(), image_size=80)
    image = placeholder.content.controls[0]
    assert (image.width, image.height) == (80, 80)
    assert placeholder.set_image_size(120) and (image.width, image.height) == (120, 120)
    assert not placeholder.set_image_size(120)

    photo = tmp_path / "p.png"
    photo.write_bytes(b"")
    monkeypatch.setattr(Contact, "get_latest_profile_image_name", lambda self: "p.png")
    monkeypatch.setattr("app.ui.widgets.contact_card.Paths.get_image_path", staticmethod(lambda: tmp_path))
    card = ContactCard(_contact("p.png"), image_size=72)
    image = card.content.controls[0]
    assert (image.width, image.height) == (72, 72)
    assert card.set_image_size(150)
    assert (image.width, image.height, image.stack.width, image.photo.width) == (150, 150, 150, 150)

    wrap = ContactCard(_contact(), wrap=True)
    assert not wrap.set_image_size(64) and wrap.content.controls[0].controls[-1].width == ContactCard.IMAGE_WRAP


########### the contacts page follows the window's width
class Earlier:
    """a resize listener attached before the list"""
    def __init__(self):
        self.calls = 0

    def __call__(self, e):
        self.calls += 1


@pytest.fixture
def window(monkeypatch):
    page = SimpleNamespace(width=320, on_resize=None)
    monkeypatch.setattr(ContactList, "_page", lambda self: page)
    monkeypatch.setattr(ContactList, "update", lambda self: None)
    monkeypatch.setattr(theme, "SIZE_FACTOR", 1.0)
    return page


def test_contacts_page_cards_follow_the_window_width(window, monkeypatch):
    monkeypatch.setattr(Hub, "get_contacts", classmethod(lambda cls: [{"id": 1, "name": "Vertebra"}]))
    monkeypatch.setattr(Hub, "access_token", "token")
    earlier = Earlier()
    window.on_resize = earlier
    contacts = ContactsPage(Navigator())
    # what ContactsPage.on_enter / on_leave do with the list, after and before the side menu
    contacts.list_view.attach()
    contacts.list_view.load()
    card = list(contacts.list_view._cards.values())[0]
    assert card._image_size == ContactCard.image_size(320) < 150

    window.width = 800
    window.on_resize(SimpleNamespace(width=800))
    assert card._image_size == 150 and earlier.calls == 1

    window.width = 360
    window.on_resize(SimpleNamespace(width=360))
    assert card._image_size == ContactCard.image_size(360) < 150 and earlier.calls == 2

    contacts.list_view.detach()
    assert window.on_resize is earlier
