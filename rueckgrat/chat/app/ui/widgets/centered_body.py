"""#249 a page's body under its full-width header (the conversation, the conversations, the contacts): at most
CONTENT_MAX_WIDTH wide and centred on the window, not on the space left beside the menu on the left or a docked panel on
the right. when that space is off-centre it is pushed aside only as far as it must to stay in it. narrower than
CONTENT_MAX_WIDTH it fills the space as before"""
import flet as ft

CONTENT_MAX_WIDTH = 1200


class CenteredBody(ft.Row):
    def __init__(self, content: ft.Control, left=None):
        """content: the body (expands to the width given it). left(): how far the space starts from the window's left
        edge (the menu when shown, the page's margin)"""
        self._left = left or (lambda: 0)
        self._spacer = ft.Container(width=0)
        self._body = ft.Container(content=content, expand=True)
        super().__init__([self._spacer, self._body], expand=True, spacing=0,
                         vertical_alignment=ft.CrossAxisAlignment.STRETCH, on_size_change=self._on_size)

    def body_width(self) -> float | None:
        """None: the body fills the space"""
        return self._body.width

    def body_offset(self) -> float:
        """how far the body starts from the space's left edge"""
        return self._spacer.width or 0

    def _window_width(self) -> float:
        try:
            return (self.page.width or 0) if self.page else 0
        except RuntimeError:
            return 0

    def _on_size(self, e) -> None:
        space = e.width or 0
        if space <= 0:
            return
        if space <= CONTENT_MAX_WIDTH:
            width, offset = None, 0
        else:
            width = CONTENT_MAX_WIDTH
            window = self._window_width() or space + self._left()
            offset = window / 2 - width / 2 - self._left()
            offset = max(0, min(space - width, offset))
        if width == self._body.width and offset == self.body_offset():
            return
        self._body.width = width
        self._body.expand = width is None
        self._spacer.width = offset
        try:
            if self.page:
                self.update()
        except RuntimeError:
            pass
