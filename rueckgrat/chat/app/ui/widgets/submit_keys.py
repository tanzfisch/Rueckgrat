import flet as ft
from app.utils import RueckgratConfig
from rueckgrat_client.common import Debounce


class SubmitKeys:
    """the send keys of the text inputs of a page (chat, image tool): the user setting of the chat decides, enter sends
    (shift+enter is a new line), else ctrl+enter sends. attach() it to each text field, hand on_keyboard to the page
    (page.on_keyboard_event: flet has no ctrl+enter for a field), and ask is_focused() for the keyboard handling of the page.
    the send button calls submit(). #282 a fast double click or key press sends once"""

    def __init__(self, on_submit):
        self._on_submit = Debounce(on_submit)               # #282 keys and the send button send once
        self._enter_sends = RueckgratConfig().enter_sends   # user setting, else ctrl+enter sends
        self._focused: set[int] = set()                     # the attached fields that have the focus

    def attach(self, field: ft.TextField):
        key = id(field)
        field.shift_enter = self._enter_sends                 # enter sends, shift+enter is a new line
        field.on_submit = (lambda e: self._on_submit()) if self._enter_sends else None
        field.on_focus = lambda e: self._focused.add(key)
        field.on_blur = lambda e: self._focused.discard(key)

    def submit(self, e=None):
        """the send button"""
        self._on_submit()

    def is_focused(self) -> bool:
        return bool(self._focused)

    def clear_focus(self):
        self._focused.clear()

    def on_keyboard(self, e: ft.KeyboardEvent):
        if e.key == "Enter" and e.ctrl and self.is_focused() and not self._enter_sends:   # enter_sends: on_submit sends
            self._on_submit()
