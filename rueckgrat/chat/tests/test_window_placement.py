"""the desktop window placement: save and load, a position off the screens uses the default. no window"""
from types import SimpleNamespace

import pytest

from app.utils.config import RueckgratConfig, Screen, WindowPlacement


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    return RueckgratConfig()



def _window(left=120, top=80, width=700, height=900, maximized=False):
    return SimpleNamespace(left=left, top=top, width=width, height=height, maximized=maximized)


def test_a_saved_placement_is_read_again_after_a_restart(config):
    assert config.window_placement() is None
    placement = WindowPlacement(120, 80, 700, 900)
    config.save_window_placement(placement)
    restarted = RueckgratConfig()
    loaded = restarted.window_placement()
    assert (loaded.left(), loaded.top(), loaded.width(), loaded.height(), loaded.maximized()) == (
        120, 80, 700, 900, False
    )


def test_a_maximized_window_is_saved_with_its_size(config):
    config.save_window_placement(WindowPlacement.from_window(_window(10, 20, 1920, 1080, maximized=True)))
    loaded = RueckgratConfig().window_placement()
    assert loaded.maximized() is True
    assert (loaded.left(), loaded.top(), loaded.width(), loaded.height()) == (10, 20, 1920, 1080)


def test_saving_the_window_on_the_first_start_does_not_count_as_set_up(config):
    """a window move must not flip has_config() on this instance (the first start still shows
    the network settings; Android reuses the process and does not read the file again)"""
    assert not config.has_config()
    config.save_window_placement(WindowPlacement(1, 2, 600, 1200))
    assert not config.has_config()
    assert RueckgratConfig().window_placement().width() == 600


def test_incomplete_or_invalid_values_are_ignored(config):
    config.config["window"] = {"left": "10", "top": "20", "width": "600"}
    config._write()
    assert RueckgratConfig().window_placement() is None
    config.config["window"] = {"left": "10", "top": "20", "width": "0", "height": "800"}
    config._write()
    assert RueckgratConfig().window_placement() is None
    config.config["window"] = {"left": "x", "top": "20", "width": "600", "height": "800"}
    config._write()
    assert RueckgratConfig().window_placement() is None
    assert WindowPlacement.from_window(_window(left=None)) is None


def test_a_placement_on_a_screen_is_kept():
    screens = [Screen(0, 0, 1920, 1080)]
    assert WindowPlacement(100, 80, 600, 800).is_on_screen(screens)
    # still on this screen if a strip of the window hangs off the left edge
    assert WindowPlacement(-40, 100, 600, 800).is_on_screen(screens)


def test_a_placement_on_an_unplugged_monitor_falls_back():
    """the window was on a second display that is gone"""
    remaining = [Screen(0, 0, 1920, 1080)]
    assert not WindowPlacement(2000, 100, 600, 800).is_on_screen(remaining)
    assert not WindowPlacement(-2000, -1000, 600, 800).is_on_screen(remaining)


def test_without_known_screens_the_saved_position_is_kept():
    assert WindowPlacement(3000, 2000, 600, 800).is_on_screen([])
    assert not WindowPlacement(100, 80, 0, 800).is_on_screen([])


def test_apply_and_from_window_round_trip():
    window = _window()
    placement = WindowPlacement.from_window(window)
    target = _window(0, 0, 1, 1, maximized=True)
    placement.apply(target)
    assert (target.left, target.top, target.width, target.height, target.maximized) == (120, 80, 700, 900, False)


def test_parse_xrandr_reads_connected_displays():
    text = """
Screen 0: minimum 16 x 16, current 3840 x 1080, maximum 32767 x 32767
eDP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 300mm x 170mm
   1920x1080     60.00*+
HDMI-1 connected 1920x1080+1920+0 (normal left inverted right x axis y axis) 500mm x 280mm
   1920x1080     60.00*+
DP-2 disconnected (normal left inverted right x axis y axis)
"""
    screens = WindowPlacement.parse_xrandr(text)
    assert [(s.left(), s.top(), s.width(), s.height()) for s in screens] == [
        (0, 0, 1920, 1080),
        (1920, 0, 1920, 1080),
    ]
    # the window on the second display is on screen, not after that display is gone
    placement = WindowPlacement(2000, 100, 600, 800)
    assert placement.is_on_screen(screens)
    assert not placement.is_on_screen(screens[:1])

def test_a_window_without_a_position_keeps_the_last_one():
    """wayland may not report left and top; the size is still saved"""
    previous = WindowPlacement(40, 50, 1200, 800)
    window = _window(left=None, top=None, width=1400, height=900)
    assert WindowPlacement.from_window(window) is None
    placement = WindowPlacement.from_window(window, previous)
    assert (placement.left(), placement.top(), placement.width(), placement.height()) == (40, 50, 1400, 900)


def test_parse_mutter_uses_the_logical_layout():
    """gnome reports the mode in hardware pixels and the layout in logical ones (mode / scale)"""
    text = (
        "(uint32 1, ["
        "(('DP-1', 'DEL', 'DELL', 'ABC'), "
        "[('3840x2160@60', 3840, 2160, 60.0, 1.25, [1.0, 1.25], {'is-current': <true>})], "
        "{'display-name': <'Dell'>}), "
        "(('DP-2', 'DEL', 'DELL', 'DEF'), "
        "[('3840x2160@60', 3840, 2160, 60.0, 1.25, [1.0, 1.25], {'is-current': <true>})], "
        "{'display-name': <'Dell'>})"
        "], ["
        "(0, 0, 1.25, uint32 0, true, [('DP-1', 'DEL', 'DELL', 'ABC')], @a{sv} {}), "
        "(3072, 0, 1.25, 0, false, [('DP-2', 'DEL', 'DELL', 'DEF')], {})"
        "], {'layout-mode': <uint32 1>})"
    )
    screens = WindowPlacement.parse_mutter(text)
    assert [(s.left(), s.top(), s.width(), s.height()) for s in screens] == [
        (0, 0, 3072, 1728),
        (3072, 0, 3072, 1728),
    ]
    # a window on the second display is on screen, and off it when that display is gone
    placement = WindowPlacement(3200, 100, 1200, 800)
    assert placement.is_on_screen(screens)
    assert not placement.is_on_screen(screens[:1])

def test_a_maximized_window_keeps_the_last_normal_size():
    """the maximized size is not stored, so unmaximize after a restart still has the old size"""
    previous = WindowPlacement(120, 80, 700, 900)
    window = _window(0, 0, 1920, 1080, maximized=True)
    placement = WindowPlacement.from_window(window, previous)
    assert placement.maximized() is True
    assert (placement.left(), placement.top(), placement.width(), placement.height()) == (120, 80, 700, 900)


def test_the_default_desktop_window_is_wider_than_tall():
    assert WindowPlacement.DEFAULT_WIDTH > WindowPlacement.DEFAULT_HEIGHT
