"""COD-95 the cameras page's top bar for a user who may only look at the surveillance (no Scan) holds only controls: a
None in a Row's controls makes Flutter fail to build the page (a grey box for the whole window). no window"""
from app.utils import Hub
from app.ui.widgets import CamerasPage


def test_the_top_bar_holds_no_empty_place_for_viewers_and_managers(monkeypatch):
    for allowed in (False, True):
        monkeypatch.setattr(Hub, "surveillance_manage_allowed", allowed)
        for cameras in (CamerasPage(lambda: None), CamerasPage(manage=False)):
            bar = cameras.content.controls[0]
            assert None not in bar.controls
            assert all(c is not None for row in cameras.content.controls if hasattr(row, "controls") for c in row.controls)
