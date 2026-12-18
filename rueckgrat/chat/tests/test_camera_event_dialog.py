"""#273 the surveillance app's event dialog (CameraEventDialog): the picture large and zoomable, the clip controls,
the details in one slim strip and naming an unknown face. no window, no hub: the controls are never put on a page"""
import asyncio
import math
from types import SimpleNamespace

import flet as ft
import pytest

from rueckgrat_client.ui.camera_event_dialog import CameraEventDialog

NOW = 1_800_000_000.0


def event(frames=0, faces=()):
    return {"id": 5, "camera_id": 2, "started_at": NOW - 5, "ended_at": NOW - 3, "message": "person detected",
            "faces": list(faces), "frames": frames}


class FakeClip:
    """the Hub's clip of an event: three frames, each a second apart"""

    def __init__(self):
        self.asked = []

    def get_camera_event_frames(self, event_id):
        return [{"id": 11, "at": NOW - 10}, {"id": 12, "at": NOW - 9}, {"id": 13, "at": NOW - 8}]

    def get_camera_event_frame(self, event_id, frame_id):
        self.asked.append(frame_id)
        return f"frame-{frame_id}".encode()


@pytest.fixture
def page(monkeypatch):
    fake = SimpleNamespace(width=1600, height=900, updates=0)
    fake.update = lambda *a: setattr(fake, "updates", fake.updates + 1)
    fake.run_task = lambda handler, *args: None
    monkeypatch.setattr(CameraEventDialog, "page", property(lambda self: fake), raising=False)
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 0)
    return fake


def picture(dialog) -> ft.Control:
    return dialog.content.controls[0]


def texts(dialog) -> list[str]:
    return [t.value for row in dialog.content.controls[1:] for t in row.controls if isinstance(t, ft.Text)]


def test_the_picture_can_be_zoomed_and_panned(page):
    dialog = CameraEventDialog("Door", event(), b"snap")
    viewer = picture(dialog)
    assert isinstance(viewer, ft.InteractiveViewer) and viewer._c == "InteractiveViewer"
    assert viewer.scale_enabled and viewer.pan_enabled and viewer.min_scale == 1.0 and viewer.max_scale > 1
    assert isinstance(viewer.content, ft.Image) and viewer.content.src == b"snap"
    assert viewer.width and viewer.height                     # bounded, the viewer needs a size


def test_the_picture_takes_most_of_the_window_and_the_dialog_is_tight(page):
    dialog = CameraEventDialog("Door", event(frames=3), b"snap", clip=FakeClip())
    assert picture(dialog).width == CameraEventDialog.IMAGE_WIDTH      # not shown yet
    dialog.did_mount()
    viewer = picture(dialog)
    assert viewer.width == round(1600 * 0.9) and viewer.height == round(900 * 0.66)
    assert viewer.content.width == viewer.width and viewer.content.height == viewer.height
    assert dialog.content.width == viewer.width
    assert dialog.content.tight and dialog.content.scroll is None     # no empty space above Close
    assert dialog.content.controls[-1].wrap                           # the details are one strip that wraps
    page.width, page.height = None, None                              # unknown window size: a sensible fallback
    dialog.did_mount()
    assert viewer.width == round(1280 * 0.9) and viewer.height == round(800 * 0.66)


def test_the_clip_controls_step_and_play_through_the_frames(page):
    clip = FakeClip()
    dialog = CameraEventDialog("Door", event(frames=3), b"snap", clip=clip)
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    asyncio.run(dialog.load_clip())
    assert picture(dialog).src == b"snap" and "3 frames" in label.value
    asyncio.run(following.on_click(None))
    assert dialog.frame_index() == 0 and picture(dialog).src == b"frame-11" and label.value.startswith("1/3")
    asyncio.run(previous.on_click(None))
    assert dialog.frame_index() == 0
    dialog.open = True
    asyncio.run(play.on_click(None))
    assert dialog.frame_index() == 2 and picture(dialog).src == b"frame-13" and clip.asked == [11, 12, 13]
    assert play.icon == ft.Icons.PLAY_ARROW
    viewer = picture(dialog)
    dialog.did_mount()                                        # resized: still the same zoomable picture
    assert picture(dialog) is viewer and isinstance(viewer, ft.InteractiveViewer)


def test_a_clip_without_a_snapshot_gets_a_zoomable_picture(page):
    dialog = CameraEventDialog("Door", event(frames=3), None, clip=FakeClip())
    assert not isinstance(picture(dialog), ft.InteractiveViewer)      # "no snapshot" placeholder
    asyncio.run(dialog.load_clip())
    asyncio.run(dialog.show_frame(1))
    viewer = picture(dialog)
    assert isinstance(viewer, ft.Image) and isinstance(viewer, ft.InteractiveViewer) and viewer.src == b"frame-12"


def test_the_details_and_naming_an_unknown_face(page):
    named = []

    async def on_name(event, face):
        named.append(face["id"])

    dialog = CameraEventDialog("Door", event(faces=[{"id": 7, "name": ""}, {"id": 8, "name": "Ann"}]), b"snap",
                               on_name=on_name)
    shown = texts(dialog)
    for value in ["Door", "person detected", "2 s", "unknown person 1", "Ann"]:
        assert value in shown
    assert dialog.content.controls[-1] is dialog._details
    buttons = [c for c in dialog.content.controls[-1].controls if isinstance(c, ft.TextButton)]
    assert len(buttons) == 2                                  # the unknown face can be named, #308 the named one changed
    button = buttons[0]
    assert isinstance(button, ft.TextButton) and button.content == "Who is this?"
    asyncio.run(button.on_click(None))
    assert named == [7] and not dialog.open
    assert buttons[1].content == "Change"                     # #308 a face named wrong
    dialog.open = True
    asyncio.run(buttons[1].on_click(None))
    assert named == [7, 8] and not dialog.open
    dialog._close_clicked(None)
    assert not dialog.open


def feed_event(ended=None, message="feed interrupted: stream lost"):
    return {"id": 9, "camera_id": 2, "kind": "feed_interrupted", "started_at": NOW - 725, "ended_at": ended, "message": message,
            "faces": [], "frames": 0, "has_image": False}


def placeholder_texts(placeholder) -> list[str]:
    return [c.value for c in placeholder.content.controls if isinstance(c, ft.Text)]


def test_an_interrupted_feed_without_a_snapshot_shows_a_placeholder_with_the_reason_and_how_long(page):
    dialog = CameraEventDialog("Door", feed_event(), None)
    placeholder = picture(dialog)
    assert isinstance(placeholder, ft.Container) and not isinstance(placeholder, ft.Image) and placeholder.bgcolor == ft.Colors.BLACK
    assert any(isinstance(c, ft.Icon) and c.icon == ft.Icons.VIDEOCAM_OFF for c in placeholder.content.controls)
    texts_ = placeholder_texts(placeholder)
    assert texts_[0] == "feed interrupted: stream lost" and texts_[1].endswith(", still going on") and texts_[1].startswith("since ")
    assert dialog.title.value == "feed interrupted: stream lost"
    shown = texts(dialog)
    assert "Door" in shown and "feed interrupted: stream lost" in shown and "going on" in shown
    assert not dialog._clip_row.visible or dialog._clip is None                      # no clip controls: it has no frames
    dialog.did_mount()                                                               # resized with the window like a picture
    assert placeholder.width == round(1600 * 0.9) and placeholder.height == round(900 * 0.66) and dialog.content.width == placeholder.width


def test_an_ended_interruption_says_how_long_it_lasted_and_one_with_a_black_frame_shows_it(page):
    ended = feed_event(NOW - 5, "feed interrupted: black screen")
    assert placeholder_texts(picture(CameraEventDialog("Door", ended, None)))[1].endswith(", 12 min 00 s")
    assert "12 min 00 s" in texts(CameraEventDialog("Door", ended, None))
    dialog = CameraEventDialog("Door", ended, b"black-frame")
    assert isinstance(picture(dialog), ft.InteractiveViewer) and picture(dialog).content.src == b"black-frame"
    assert CameraEventDialog("Door", event(), None).content.controls[0].content.value == "no snapshot"      # other events as before


def test_a_camera_down_event_without_a_snapshot_shows_the_placeholder_with_its_own_label_and_icon_colour(page):
    down = {**feed_event(NOW - 5, "camera down: stream lost"), "kind": "camera_down"}
    dialog = CameraEventDialog("Door", down, None)
    placeholder = picture(dialog)
    assert isinstance(placeholder, ft.Container) and not isinstance(placeholder, ft.Image)
    icon = next(c for c in placeholder.content.controls if isinstance(c, ft.Icon))
    interrupted = next(c for c in picture(CameraEventDialog("Door", feed_event(), None)).content.controls if isinstance(c, ft.Icon))
    assert icon.icon == ft.Icons.VIDEOCAM_OFF and icon.color != interrupted.color
    assert placeholder_texts(placeholder)[0] == "camera down: stream lost" and dialog.title.value == "camera down: stream lost"
    assert "camera down: stream lost" in texts(dialog) and "12 min 00 s" in texts(dialog)


########### #302 clips of 5 frames a second, and old ones of 1
def test_a_clip_tells_its_frame_rate_and_plays_in_real_time_by_its_frames_times(page, monkeypatch):
    old = [{"id": 1, "at": 100.0}, {"id": 2, "at": 101.0}, {"id": 3, "at": 102.0}]
    new = [{"id": i, "at": 100.0 + i * 0.2} for i in range(6)]
    assert CameraEventDialog.rate_text(old) == ", 1 a second" and CameraEventDialog.rate_text(new) == ", 5 a second"
    assert CameraEventDialog.rate_text(new[:1]) == ""
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 1.0)
    dialog = CameraEventDialog("Door", event(frames=3), b"snap", clip=FakeClip())
    dialog._frames = new
    assert [dialog._play_seconds(i) for i in range(6)] == pytest.approx([0.2] * 5 + [1.0])
    dialog._frames = old
    assert [dialog._play_seconds(i) for i in range(3)] == [1.0, 1.0, 1.0]
    monkeypatch.setattr(CameraEventDialog, "PLAY_SECONDS", 0)
    assert dialog._play_seconds(0) == 0


def test_who_is_this_under_a_camera_on_its_own_needs_no_dialog_on_the_page():
    """#302 in the timeline's single camera view the dialog is never added to the page, only its details are shown:
    asking who a face is must not update the dialog itself"""
    named, refreshed = [], []

    async def on_name(event, face):
        named.append(face["id"])

    dialog = CameraEventDialog("Door", event(faces=[{"id": 7, "name": ""}]), b"snap", on_name=on_name)
    dialog._refresh = lambda: refreshed.append(True)          # as CamerasPage does there: the page draws the details
    button = [c for c in dialog.content.controls[-1].controls if isinstance(c, ft.TextButton)][0]
    asyncio.run(button.on_click(None))
    assert named == [7] and refreshed == [True]

    plain = CameraEventDialog("Door", event(faces=[{"id": 7, "name": ""}]), b"snap", on_name=on_name)
    button = [c for c in plain.content.controls[-1].controls if isinstance(c, ft.TextButton)][0]
    asyncio.run(button.on_click(None))                         # not shown anywhere: no error either
    assert named == [7, 7]


def test_the_jump_to_beginning_button_shows_the_first_frame_again(page):
    clip = FakeClip()
    dialog = CameraEventDialog("Door", event(frames=3), b"snap", clip=clip)
    beginning, previous, play, following, label = dialog.content.controls[1].controls
    assert beginning.tooltip == "Jump to beginning"
    bar, rewind = beginning.icon.controls                       # |<< : an upright bar and the two triangles of fast rewind
    assert bar.content.icon == ft.Icons.HORIZONTAL_RULE and bar.rotate == math.pi / 2
    assert rewind.icon == ft.Icons.FAST_REWIND and bar.left < rewind.left
    assert ft.Icons.REPLAY not in (bar.content.icon, rewind.icon)
    asyncio.run(dialog.load_clip())
    dialog.open = True
    asyncio.run(play.on_click(None))                          # played to the last frame
    assert dialog.frame_index() == 2
    asyncio.run(beginning.on_click(None))
    assert dialog.frame_index() == 0 and picture(dialog).src == b"frame-11" and label.value.startswith("1/3")
    asyncio.run(beginning.on_click(None))                     # already at the first frame: stays there
    assert dialog.frame_index() == 0
    asyncio.run(play.on_click(None))                          # and plays again to the end, frames from the cache
    assert dialog.frame_index() == 2 and clip.asked == [11, 12, 13]
