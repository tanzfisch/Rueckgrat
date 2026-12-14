import flet as ft

from .camera_tile import CameraTile


class CameraGrid(ft.GridView):
    """#273 the cameras side by side (CameraTile), as many per row as fit TILE_WIDTH, in the cameras' 16:9"""

    TILE_WIDTH = 480

    def __init__(self, aspect_ratio: float = 16 / 9, **kwargs):
        """aspect_ratio: of a cell, the timeline's cells have their caption under the camera's 16:9"""
        super().__init__(expand=True, max_extent=self.TILE_WIDTH, child_aspect_ratio=aspect_ratio, spacing=8, run_spacing=8,
                         padding=8, **kwargs)

    def show(self, tiles: list[ft.Control]):
        """these tiles (CameraTile, or the timeline's cells around them) instead of the ones before (theirs stop when
        they are unmounted)"""
        self.controls = list(tiles)
        try:
            self.update()
        except RuntimeError:
            pass    # not on a page yet: shown when it is added

    def tiles(self) -> list[ft.Control]:
        return list(self.controls)
