"""the software video rendering fallback of this device (Settings > Preferences > Video): kept in the surveillance
settings file, shown as a switch, and passed to the camera tiles' video players. no window, the hub is a stand-in"""
import asyncio

import flet as ft
import flet_video as ftv
import pytest

from app.main import SurveillanceApp
from app.surveillance_config import SurveillanceConfig
from app.ui import CamerasPage, SettingsPage
from rueckgrat_client.common.camera.ui.camera_tile import CameraTile
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
from rueckgrat_client.ui.settings_section import SettingsSection
from rueckgrat_client.utils.hub import Hub


class FakePage:
    def __init__(self):
        self.controls, self.title, self.padding, self.tasks = [], "", 0, []

    def run_task(self, handler, *args):
        self.tasks.append((handler, args))

    def update(self):
        pass


CAMERAS = [{"id": 1, "name": "Cam 1", "status": "ok", "streams": [{"kind": "main"}, {"kind": "sub"}]}]


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return SurveillanceConfig()


@pytest.fixture
def hub(monkeypatch, config):
    Hub.init(config)
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (CAMERAS, True)))
    monkeypatch.setattr(Hub, "camera_stream_url", classmethod(lambda cls, camera_id, kind: f"https://hub.invalid/{camera_id}/{kind}"))
    monkeypatch.setattr(Hub, "auth_headers", classmethod(lambda cls: {}))
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "has_stored_session", classmethod(lambda cls: False))


def test_software_video_rendering_is_off_by_default_and_kept_in_the_settings_file(config):
    assert config.software_video_rendering is False
    config.software_video_rendering = True
    assert SurveillanceConfig().software_video_rendering is True
    assert "software_video_rendering = true" in config.config_path.read_text()
    config.software_video_rendering = False
    assert SurveillanceConfig().software_video_rendering is False


def test_the_preferences_show_the_software_video_rendering_switch(config, hub):
    settings = SettingsPage(lambda: None, lambda: None, lambda: None)
    preferences = settings.pages["Preferences"]
    assert isinstance(preferences, PreferencesSettingsPage)
    sections = [c for c in preferences.controls if isinstance(c, SettingsSection)]
    assert "Video" in [s.controls[0].value for s in sections]
    assert preferences.software_video_switch.value is False
    preferences.software_video_switch.value = True
    preferences.on_software_video_changed()
    assert SurveillanceConfig().software_video_rendering is True
    reopened = SettingsPage(lambda: None, lambda: None, lambda: None).pages["Preferences"]
    assert reopened.software_video_switch.value is True


def test_a_tile_uses_hardware_rendering_unless_software_rendering_is_asked():
    hardware = CameraTile("Cam 1", "https://hub.invalid/1/sub")._video
    assert isinstance(hardware, ftv.Video)
    assert hardware.configuration.enable_hardware_acceleration is True
    assert hardware.configuration.mpv_properties["profile"] == "low-latency"
    software = CameraTile("Cam 1", "https://hub.invalid/1/sub", software_video_rendering=True)._video
    assert software.configuration.enable_hardware_acceleration is False
    assert software.configuration.mpv_properties["profile"] == "low-latency"


def test_the_cameras_of_the_app_use_the_devices_software_video_rendering(config, hub):
    app = SurveillanceApp(FakePage(), config)
    cameras = app._cameras()
    assert isinstance(cameras, CamerasPage)
    asyncio.run(cameras.reload())
    tiles = [tile for _, tile in cameras._live_tiles]
    assert tiles and all(tile._video.configuration.enable_hardware_acceleration is True for tile in tiles)

    config.software_video_rendering = True
    cameras = app._cameras()          # built anew when the settings are left
    asyncio.run(cameras.reload())
    tiles = [tile for _, tile in cameras._live_tiles]
    assert tiles and all(tile._video.configuration.enable_hardware_acceleration is False for tile in tiles)
    single = cameras._tile(CAMERAS[0], "main", None)     # the camera on its own
    assert single._video.configuration.enable_hardware_acceleration is False
