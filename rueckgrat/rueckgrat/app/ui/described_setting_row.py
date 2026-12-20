"""#311 one settings row in the layout of the alarm settings: the key and its value on the left, a description on the right."""

import flet as ft


class DescribedSettingRow(ft.Row):
    """A setting control (text field, dropdown, switch or check box) with a grey description beside it.

    Same layout as the alarm settings of the surveillance app's Alarms dialog: every value control has the same width,
    the description is a small grey text to its right, vertically centred. Buttons that belong to the setting (e.g.
    "Generate") go between the control and the description.
    """

    FIELD_WIDTH = 420  # twice the 210 of CameraCategoriesDialog.CONTROL_FIELD_WIDTH of the alarm settings

    def __init__(self, control: ft.Control, description: str, *buttons: ft.Control):
        self._control = control
        left: ft.Control = control
        if isinstance(control, (ft.Switch, ft.Checkbox)):
            # a width on a switch or check box scales it up to that width, so it keeps its normal size and a
            # left-aligned container of the field width holds the left column instead
            control.label_position = ft.LabelPosition.RIGHT
            left = ft.Container(content=control, width=self.FIELD_WIDTH, alignment=ft.Alignment.CENTER_LEFT)
        else:
            control.width = self.FIELD_WIDTH
        self._left = left
        super().__init__(
            [left, *buttons, ft.Text(description, expand=True, size=12, color=ft.Colors.GREY_500)],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            margin=ft.Margin.symmetric(vertical=4),
        )

    def get_left(self) -> ft.Control:
        """The left column of the row: the control itself, or the container holding a switch or check box."""
        return self._left

    def get_control(self) -> ft.Control:
        return self._control
