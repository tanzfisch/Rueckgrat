"""#253 the profile page's circumstances: fill_form shows them as cards, get_data gives them back, an edit, an added and
a deleted one go to the hub, a contact without circumstances saves as before. no window: the page is never on a page"""
import flet as ft
import pytest

from app.utils import Hub
from app.ui.profile_page import ProfilePage, CircumstanceCard

PROFILE = {
    "background_hook": "a coach", "body_language": "calm", "style": "suit", "sfw": "SFW",
    "objectives": {"primary": "help", "secondary": ["global one"]},
    "interaction_style": {"tone": "warm", "engagement": "steady", "quirks": ["puns"]},
    "image_parameters": {"seed": 1, "steps": 40, "cfg": 5.0},
    "tts_parameters": {"voice_id": ""},
}
BEACH = {"description": "at the beach", "objectives": {"secondary": ["suggest a swim", "build a sand castle"]},
         "interaction_style": {"tone": "playful", "quirks": ["sings"]}, "style": "swimwear"}
TRAINING = {"description": "a workout", "body_language": "claps the pace"}


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(ft.BaseControl, "update", lambda self: None)
    monkeypatch.setattr(Hub, "get_predefined_voices", classmethod(lambda cls: []))
    return ProfilePage(lambda *a, **k: None)


def contact(profile):
    return {"identity": {"name": "Ada", "gender": "female", "role": "Coach", "personality": "warm"}, "profile": profile}


def cards(page) -> dict:
    return {card.name(): card.circumstance() for card in page.circumstances.controls}


def test_circumstances_round_trip(page):
    page.fill_form(contact({**PROFILE, "circumstances": {"beach": BEACH, "training": TRAINING}}))
    assert cards(page) == {"beach": BEACH, "training": TRAINING}
    data = page.get_data()
    assert data["profile"]["circumstances"] == {"beach": BEACH, "training": TRAINING}
    assert data["profile"]["objectives"] == PROFILE["objectives"]          # the global sheet unchanged


def test_edit_add_and_delete(page):
    page.fill_form(contact({**PROFILE, "circumstances": {"beach": BEACH, "training": TRAINING}}))
    beach, training = page.circumstances.controls
    beach._fields[2][2].value = "silly"                 # its tone
    beach._fields[1][2].value = ""                      # no own secondary objectives: the global ones
    page.remove_circumstance(training)
    page.add_circumstance()
    added = page.circumstances.controls[-1]
    assert isinstance(added, CircumstanceCard)
    added._name.value = " work "
    added._fields[0][2].value = "talking about work"
    page.add_circumstance()                             # left without a key: not saved
    circumstances = page.get_data()["profile"]["circumstances"]
    assert circumstances == {"beach": {"description": "at the beach", "interaction_style": {"tone": "silly", "quirks": ["sings"]}, "style": "swimwear"},
                             "work": {"description": "talking about work"}}


def test_a_contact_without_circumstances_saves_as_before(page):
    page.fill_form(contact(dict(PROFILE)))
    assert page.circumstances.controls == []
    assert "circumstances" not in page.get_data()["profile"]
    page.fill_form(contact({**PROFILE, "circumstances": {"beach": BEACH}}))
    page.remove_circumstance(page.circumstances.controls[0])
    assert "circumstances" not in page.get_data()["profile"]     # the last one deleted: none left


def test_clear_form_drops_the_cards(page):
    page.fill_form(contact({**PROFILE, "circumstances": {"beach": BEACH}}))
    page.clear_form()
    assert page.circumstances.controls == []
