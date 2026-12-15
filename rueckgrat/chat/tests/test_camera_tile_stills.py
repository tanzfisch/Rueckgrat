"""#273 a camera tile's stills: none asked for while the camera has no login or no stream, and slower while they fail.
small tests, no window and no camera: the tile is never put on a page, its snapshot and its waits are stand-ins"""
import asyncio

from rueckgrat_client.common.camera.ui.camera_tile import CameraTile


class Page:
    def __init__(self):
        self.tasks = []

    def run_task(self, handler, *args):
        self.tasks.append(handler)


def tile_on_page(status: str, images: list) -> tuple[CameraTile, Page, list]:
    asked = []

    def snapshot():
        asked.append(1)
        return images.pop(0) if images else None

    tile = CameraTile("C100", snapshot=snapshot, status=status)
    page = Page()
    tile._page = lambda: page
    tile.update = lambda: None
    return tile, page, asked


def run_loop(tile: CameraTile, waits: list, stop_after: int):
    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) >= stop_after:
            tile._polling = False

    real_sleep = asyncio.sleep
    asyncio.sleep = sleep
    try:
        asyncio.run(tile._snapshot_loop())
    finally:
        asyncio.sleep = real_sleep


def test_a_camera_that_needs_a_login_or_has_no_stream_is_not_asked_for_stills():
    for status in ("needs login", "no stream found"):
        tile, page, asked = tile_on_page(status, [])
        tile.did_mount()
        assert page.tasks == [] and not tile._polling and asked == []
        assert tile._status.value == status and tile._status.visible      # the status is shown instead


def test_a_camera_with_a_stream_is_asked_for_stills_and_a_status_change_stops_and_starts_them():
    tile, page, asked = tile_on_page("", [])
    tile.did_mount()
    assert len(page.tasks) == 1 and tile._polling
    tile.set_status("needs login")
    assert not tile._polling
    tile.set_status("")
    assert len(page.tasks) == 2 and tile._polling


def test_failing_stills_are_asked_for_less_often_and_a_still_resets_the_wait():
    tile, page, asked = tile_on_page("", [None, None, None, None, b"jpeg", None])
    tile.did_mount()
    waits = []
    run_loop(tile, waits, stop_after=6)
    assert waits == [2, 5, 15, 15, 2, 2]
    assert len(asked) == 6
