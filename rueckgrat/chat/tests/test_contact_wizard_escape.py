"""Escape leaves chat's new character form like the header's back button. no window"""
import flet as ft

from app.ui.contact_wizzard import ContactWizard


class FakePage:
    on_keyboard_event = None


def wizard(monkeypatch):
    page = FakePage()
    monkeypatch.setattr(ContactWizard, "page", property(lambda self: page), raising=False)
    back = []
    w = ContactWizard(lambda *a, **k: None)
    w.on_go_back = lambda e=None: back.append(1)
    w.did_mount()
    return w, page, back


def key(name):
    return ft.KeyboardEvent(name="keyboard", control=None, key=name, shift=False, ctrl=False, alt=False, meta=False)


def test_escape_goes_back(monkeypatch):
    w, page, back = wizard(monkeypatch)
    page.on_keyboard_event(key("Escape"))
    assert back == [1]


def test_other_keys_do_not_leave(monkeypatch):
    w, page, back = wizard(monkeypatch)
    page.on_keyboard_event(key("Enter"))
    assert back == []


def test_leaving_gives_the_keys_back(monkeypatch):
    w, page, back = wizard(monkeypatch)
    w.will_unmount()
    assert page.on_keyboard_event is None
