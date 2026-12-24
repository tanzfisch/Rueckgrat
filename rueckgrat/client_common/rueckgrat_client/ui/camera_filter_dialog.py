"""#294 the surveillance timeline's filter as a dialog: which cameras, which kinds of events (known and unknown faces
apart) and which importance levels (the alarm category of the first alarm rule that matches an event, Unmatched when
no rule matches) show, in three columns of checkboxes, as tall as their entries. a change shows at once, the timeline draws anew"""
import flet as ft
from ..common.i18n import t

from .app_dialog import AppDialog
from .camera_categories_dialog import CameraCategoriesDialog
from ..common.camera_alarm_rules import CameraAlarmRules


class CameraFilterDialog(AppDialog):
    """#294 the Filter dialog of CameraTimeline (the timeline), opened by its Filter button. three columns: Cameras,
    Event types and Importance, each with All and None above its checkboxes (the event types and the importance levels
    with their colour dot). Reset all shows everything again, Done closes it"""

    WIDTH = 660
    COLUMN_WIDTH = 200                  # a column, the columns wrap in a narrower window
    ROW_HEIGHT = 40                     # a checkbox
    HEAD_HEIGHT = 48                    # a column's title with All and None
    COLUMN_SPACING = 16                 # between the columns beside each other
    RUN_SPACING = 12                    # between the columns' rows when they wrap
    CHROME_HEIGHT = 180                 # the window and the dialog around its content: insets, title, actions, paddings
    MIN_CONTENT_HEIGHT = 120
    UNMATCHED = "unmatched"             # an event no alarm rule matches (red)
    LEVELS = CameraAlarmRules.CATEGORIES + (UNMATCHED,)

    def __init__(self, timeline, **kwargs):
        self._timeline = timeline
        self._columns = ft.Row([], spacing=16, run_spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.START)
        self._content = ft.Column([self._columns], tight=True, scroll=ft.ScrollMode.AUTO)
        super().__init__(title=ft.Text(t("camera_filter.title")), content=self._content,
                         actions=[ft.TextButton(t("camera_filter.reset_all"), on_click=self._reset_clicked),
                                  ft.Button(t("common.done"), on_click=self._done_clicked)],
                         actions_alignment=ft.MainAxisAlignment.END, **kwargs)
        self.fill()

    # ---------------------------------------------------------------- the columns
    @classmethod
    def level_text(cls, level: str) -> str:
        return "Unmatched" if level == cls.UNMATCHED else CameraCategoriesDialog.category_text(level)

    @classmethod
    def level_color(cls, level: str) -> str:
        return CameraAlarmRules.DEFAULT_COLOR if level == cls.UNMATCHED else CameraAlarmRules.CATEGORY_COLORS[level]

    @staticmethod
    def _dot(color: str) -> ft.Container:
        return ft.Container(width=10, height=10, border_radius=5, bgcolor=color)

    def _checkbox(self, text: str, checked: bool, changed, color: str | None = None) -> ft.Checkbox:
        label = text if color is None else ft.Row([self._dot(color), ft.Text(text, size=14, max_lines=1,
                                                                            overflow=ft.TextOverflow.ELLIPSIS)],
                                                  spacing=8, tight=True)
        return ft.Checkbox(label=label, value=checked, on_change=changed)

    def _column(self, title: str, boxes: list[ft.Checkbox], show_all, show_none) -> ft.Container:
        head = ft.Row([ft.Text(title, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREY_500, expand=True),
                       ft.TextButton(t("common.all"), on_click=show_all), ft.TextButton(t("common.none"), on_click=show_none)], spacing=0)
        # the checkboxes as tall as they are: the dialog's content scrolls as a whole when the window is too low
        return ft.Container(ft.Column([head, ft.Column(boxes, spacing=0, tight=True)], spacing=0, tight=True),
                            width=self.COLUMN_WIDTH)

    def columns(self) -> list[ft.Container]:
        """the three columns, as drawn (for the tests)"""
        return list(self._columns.controls)

    def boxes(self, column: int) -> list[ft.Checkbox]:
        """the checkboxes of a column (0 cameras, 1 event types, 2 importance)"""
        return list(self._columns.controls[column].content.controls[1].controls)

    def fill(self) -> None:
        """the columns from the timeline's cameras, kinds and importance levels and what of them shows"""
        line = self._timeline
        cameras = [self._checkbox(camera["name"], line.camera_visible(camera["id"]),
                                  lambda e, c=camera["id"]: self._camera_changed(c, e)) for camera in line.cameras()]
        kinds = [self._checkbox(line.kind_text(kind), line.kind_visible(kind),
                                lambda e, k=kind: self._kind_changed(k, e), line.kind_color(kind)) for kind in line.kinds()]
        levels = [self._checkbox(self.level_text(level), line.importance_visible(level),
                                 lambda e, l=level: self._importance_changed(l, e), self.level_color(level))
                  for level in self.LEVELS]
        self._columns.controls = [
            self._column("Cameras", cameras, lambda e: self._cameras_all(True), lambda e: self._cameras_all(False)),
            self._column("Event types", kinds, lambda e: self._kinds_all(True), lambda e: self._kinds_all(False)),
            self._column("Importance", levels, lambda e: self._importances_all(True), lambda e: self._importances_all(False)),
        ]
        self._fit_height()
        self._refresh()

    def _columns_per_row(self) -> int:
        """how many of the columns fit beside each other in the content's width"""
        width = self.content.width or self.WIDTH
        per = 1
        while per < len(self._columns.controls) and \
                (per + 1) * self.COLUMN_WIDTH + per * self.COLUMN_SPACING <= width:
            per += 1
        return per

    def columns_height(self) -> float:
        """the height of the columns as laid out: each row of them as high as its longest column"""
        heights = [self.HEAD_HEIGHT + self.ROW_HEIGHT * len(self.boxes(n)) for n in range(len(self._columns.controls))]
        per = self._columns_per_row()
        rows = [max(heights[i:i + per]) for i in range(0, len(heights), per)]
        return sum(rows) + self.RUN_SPACING * max(0, len(rows) - 1)

    def _fit_height(self) -> None:
        """the content as high as the columns, so the dialog is as tall as they need and no taller (a scrollable
        content would otherwise take all the height the window leaves), less in a lower window, where it scrolls"""
        limit = max(self.MIN_CONTENT_HEIGHT, self.window_size()[1] - self.CHROME_HEIGHT)
        self._content.height = min(self.columns_height(), limit)

    def _fit_window(self) -> None:
        super()._fit_window()           # the width, which decides whether the columns wrap
        self._fit_height()

    # ---------------------------------------------------------------- changes, shown at once
    @staticmethod
    def _checked(e) -> bool:
        return bool(e.control.value)

    def _changed(self) -> None:
        self.fill()                     # All and None change other checkboxes, and a kind's colour may change

    def _camera_changed(self, camera_id: int, e) -> None:
        self._timeline.set_camera_visible(camera_id, self._checked(e))
        self._changed()

    def _kind_changed(self, kind: str, e) -> None:
        self._timeline.set_kind_visible(kind, self._checked(e))
        self._changed()

    def _importance_changed(self, level: str, e) -> None:
        self._timeline.set_importance_visible(level, self._checked(e))
        self._changed()

    def _cameras_all(self, visible: bool) -> None:
        if visible:
            self._timeline.show_all_cameras()
        else:
            for camera in self._timeline.cameras():
                self._timeline.set_camera_visible(camera["id"], False)
        self._changed()

    def _kinds_all(self, visible: bool) -> None:
        if visible:
            self._timeline.show_all_kinds()
        else:
            for kind in self._timeline.kinds():
                self._timeline.set_kind_visible(kind, False)
        self._changed()

    def _importances_all(self, visible: bool) -> None:
        if visible:
            self._timeline.show_all_importances()
        else:
            for level in self.LEVELS:
                self._timeline.set_importance_visible(level, False)
        self._changed()

    def _reset_clicked(self, e) -> None:
        self._timeline.reset_filters()
        self._changed()

    def _done_clicked(self, e) -> None:
        self.open = False
        self._refresh()
