"""#283 the placeholder profile picture: a contact or user without a profile image (none made yet, or no image gen
installed) shows the drawn silhouette of its gender. no window: the controls are made but never put on a page"""
from pathlib import Path
from types import SimpleNamespace

import flet as ft

from app.ui import theme
from app.utils import Contact
from app.ui.widgets import ContactCard, ProfileImageView
from app.ui.widgets.header import Header

ICONS = Path(__file__).resolve().parents[1] / "assets" / "icons"


def test_the_placeholder_is_the_silhouette_of_the_gender_and_exists():
    assert theme.profile_placeholder("female").endswith(f"profile_female{theme.ICON_SUFFIX}.png")
    for gender in ("male", "", None):
        assert theme.profile_placeholder(gender).endswith(f"profile_male{theme.ICON_SUFFIX}.png")
    for gender in ("male", "female"):
        for suffix in ("", "_light"):
            assert (ICONS / f"profile_{gender}{suffix}.png").is_file()


def test_a_contact_without_an_image_shows_the_placeholder():
    card = ContactCard(Contact({"id": 1, "name": "Ada", "gender": "female", "images": []}))
    image = card.content.controls[0]
    assert isinstance(image, ft.Image) and image.src == theme.profile_placeholder("female")


def test_the_header_shows_the_placeholder_until_the_contact_has_an_image(monkeypatch):
    header = Header(lambda *a, **k: None)
    monkeypatch.setattr(Header, "page", property(lambda self: SimpleNamespace(web=False)))     # a stand-in page
    monkeypatch.setattr(header, "update", lambda: None)
    assert header.profile_label.src == theme.profile_placeholder(None)
    header.set_contact(Contact({"id": 1, "name": "Ada", "gender": "female", "images": []}))
    assert header.profile_label.src == theme.profile_placeholder("female")


def test_the_profile_image_view_placeholder_follows_the_gender():
    view = ProfileImageView(gender="female")
    assert view.content.src == theme.profile_placeholder("female")
    view.set_gender("male")
    assert view.content.src == theme.profile_placeholder("male")


def test_the_header_uses_the_same_fallback_as_the_contact_list_for_a_female_contact(monkeypatch):
    """the contact list gets GET /contacts (gender at the top), the chat and conversations header GET /contact/{id}
    (gender in "identity"). both show the female silhouette for a female contact without a profile image"""
    listed = {"id": 1, "name": "Ada", "gender": "female", "images": []}
    fetched = {"identity": {"name": "Ada", "gender": "female", "role": "", "personality": ""}, "profile": {}, "images": []}
    card = ContactCard(Contact(listed))
    header = Header(lambda *a, **k: None)
    monkeypatch.setattr(Header, "page", property(lambda self: SimpleNamespace(web=False)))
    monkeypatch.setattr(header, "update", lambda: None)
    header.set_contact(Contact(fetched))

    assert Contact(fetched).get_gender() == "female"
    assert card.content.controls[0].src == theme.profile_placeholder("female")
    assert header.profile_label.src == card.content.controls[0].src
