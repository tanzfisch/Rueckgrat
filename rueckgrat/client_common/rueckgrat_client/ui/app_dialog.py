import flet as ft
from ..common.i18n import t


class AppDialog(ft.AlertDialog):
    """a dialog of the app with one size behaviour: its content is WIDTH wide (its class's), less only in a window too
    narrow for it (the window less the dialog's margins), and follows the window while it is shown. the same margins
    around every dialog. a subclass with more to fit overrides _fit_window and calls super()"""

    WIDTH = 440                         # the content's width, as the app's other dialogs (400..560)
    MARGIN = 40                         # the window beside the dialog, each side (inset padding)
    FRAME = 48                          # the dialog around its content (content padding), both sides
    MIN_WIDTH = 240
    FALLBACK_WINDOW = (1280, 800)

    def __init__(self, **kwargs):
        self._previous_resize = None
        self._watching = False
        kwargs.setdefault("modal", False)       # closed by its buttons or a click beside it, like the People dialog
        kwargs.setdefault("inset_padding", ft.Padding.symmetric(horizontal=self.MARGIN, vertical=24))
        # a content with a width of its own keeps it, one without is WIDTH wide (as wide as it wants, less only in a
        # narrower window). fit_width=False: a content without a width of its own stays as wide as it is (a dialog
        # that was a plain AlertDialog and keeps its look)
        fit_width = kwargs.pop("fit_width", True)
        super().__init__(**kwargs)
        own = self.content.width if self.content is not None else None
        self._wanted_width = own if own is not None else (self.WIDTH if fit_width else None)
        if self.content is not None and self._wanted_width is not None:
            self.content.width = self._wanted_width

    def window_size(self) -> tuple[float, float]:
        """the window's width and height, FALLBACK_WINDOW while the dialog is not on a page"""
        try:
            width, height = self.page.width, self.page.height
        except (RuntimeError, AttributeError):
            width = height = None
        return width or self.FALLBACK_WINDOW[0], height or self.FALLBACK_WINDOW[1]

    def fitted_width(self, width: float) -> float:
        """width, or what the window leaves the content when it is narrower"""
        return max(min(self.MIN_WIDTH, width), min(width, self.window_size()[0] - 2 * self.MARGIN - self.FRAME))

    def did_mount(self):
        super().did_mount()
        page = self.page
        if hasattr(page, "on_resize") and page.on_resize != self._window_resized:      # a stand-in page has none
            self._previous_resize, page.on_resize = page.on_resize, self._window_resized
            self._watching = True
        self.fit_window()

    @classmethod
    def show_error(cls, control, message: str, title: str = "Error") -> "AppDialog | None":
        """an error as a message box of the app (Close, or a click beside it) over control's page, instead of text in a
        toolbar or a dialog. the box, None when control is not on a page"""
        try:
            page = control.page
        except (RuntimeError, AttributeError):
            return None                                 # not on a page
        if page is None or not hasattr(page, "show_dialog"):
            return None
        box = None

        def close(e):
            box.open = False
            try:
                page.update()
            except (RuntimeError, AttributeError):
                pass

        box = cls(title=ft.Text(title), content=ft.Text(message, no_wrap=False),
                  actions=[ft.TextButton(t("common.close"), on_click=close)], actions_alignment=ft.MainAxisAlignment.END)
        page.show_dialog(box)
        return box

    def will_unmount(self):
        if self._watching:
            if self.page.on_resize == self._window_resized:
                self.page.on_resize = self._previous_resize
            self._watching = False
        super().will_unmount()

    def _window_resized(self, e) -> None:
        self.fit_window()
        if self._previous_resize is not None:
            self._previous_resize(e)

    def fit_window(self) -> None:
        self._fit_window()
        self._refresh()

    def _fit_window(self) -> None:
        if self.content is not None and self._wanted_width is not None:
            self.content.width = self.fitted_width(self._wanted_width)

    def _refresh(self) -> None:
        try:
            self.update()
        except (RuntimeError, AttributeError):
            pass                                # not shown (yet)
