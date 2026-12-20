"""the software video rendering fallback of this device in chat (Settings > Preferences > Video): the shared
PreferencesSettingsPage shows the switch, it is kept in chat's rueckgrat.conf, and the cameras tool passes it to the
cameras page. no window, the hub is a stand-in"""
import asyncio

import flet as ft
import flet_video as ftv
import pytest

from app.ui.camera_viewer_page import CameraViewerPage
from app.ui.settings_page import ChatPreferencesSettingsPage, SettingsPage
from app.utils import Hub, RueckgratConfig
from rueckgrat_client.ui.preferences_settings_page import PreferencesSettingsPage
from rueckgrat_client.ui.settings_section import SettingsSection

CAMERAS = [{"id": 1, "name": "porch", "status": "ok", "streams": [{"kind": "main", "codec": "h264"},
                                                                 {"kind": "sub", "codec": "h264"}]}]


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(tmp_path))
    config = RueckgratConfig()
    Hub.init(config)
    monkeypatch.setattr(Hub, "access_token", "token")
    monkeypatch.setattr(Hub, "cameras_allowed", True)
    monkeypatch.setattr(Hub, "get_timezone", classmethod(lambda cls: "Pacific/Auckland"))
    monkeypatch.setattr(Hub, "get_predefined_voices", classmethod(lambda cls: []))
    monkeypatch.setattr(Hub, "get_tts_voice", classmethod(lambda cls: None))
    monkeypatch.setattr(Hub, "get_file_share", classmethod(lambda cls: None))
    monkeypatch.setattr(Hub, "get_cameras", classmethod(lambda cls: (list(CAMERAS), True)))
    monkeypatch.setattr(Hub, "camera_stream_url", classmethod(lambda cls, camera_id, kind: f"https://hub.invalid/{camera_id}/{kind}"))
    monkeypatch.setattr(Hub, "auth_headers", classmethod(lambda cls: {}))
    return config


def sections(preferences) -> list[str]:
    return [c.controls[0].value for c in preferences.controls if isinstance(c, SettingsSection)]


def test_chats_software_video_rendering_is_off_by_default_and_kept_in_rueckgrat_conf(config):
    assert config.software_video_rendering is False
    config.software_video_rendering = True
    assert RueckgratConfig().software_video_rendering is True
    assert config.config_path.name == "rueckgrat.conf"
    assert "software_video_rendering = true" in config.config_path.read_text()
    config.software_video_rendering = False
    assert RueckgratConfig().software_video_rendering is False


def test_chats_preferences_show_the_software_video_rendering_switch(config):
    settings = SettingsPage(lambda *a, **k: None)
    preferences = settings.pages["Preferences"]
    assert isinstance(preferences, ChatPreferencesSettingsPage) and isinstance(preferences, PreferencesSettingsPage)
    names = sections(preferences)
    assert names.count("Video") == 1
    assert names.index("Chat") < names.index("Video") < names.index("Updates")
    assert preferences.software_video_switch.value is False
    preferences.software_video_switch.value = True
    preferences.on_software_video_changed()
    assert RueckgratConfig().software_video_rendering is True
    assert SettingsPage(lambda *a, **k: None).pages["Preferences"].software_video_switch.value is True


def test_chats_cameras_tool_uses_the_devices_software_video_rendering(config):
    def tiles():
        cameras = CameraViewerPage(lambda *a, **k: None).cameras()
        asyncio.run(cameras.reload())
        return [tile for _, tile in cameras._live_tiles]

    live = tiles()
    assert live and all(isinstance(tile._video, ftv.Video) for tile in live)
    assert all(tile._video.configuration.enable_hardware_acceleration is True for tile in live)

    config.software_video_rendering = True
    live = tiles()          # the cameras tool is built anew when it is opened
    assert live and all(tile._video.configuration.enable_hardware_acceleration is False for tile in live)
