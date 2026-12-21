"""#311 the user for ssh login and sudo (like install.sh -u) as a setting of the installation configuration."""

import getpass
import json
from pathlib import Path

import flet as ft

from rueckgrat_client.ui import theme

from app.model.install_config import InstallConfig
from app.model.lan_discovery import LanDiscovery
from app.model.model_registry import ModelRegistry
from app.ui.config_editor_view import ConfigEditorView
from app.ui.described_setting_row import DescribedSettingRow
from app.ui.discovery_panel import DiscoveryPanel


def _other_user() -> str:
    return getpass.getuser() + "_other"


def test_default_user_is_the_user_the_application_was_started_with():
    cfg = InstallConfig.create_starter()
    assert cfg.get_sudo_user() == getpass.getuser()
    assert InstallConfig.from_dict({"hosts": []}).get_sudo_user() == getpass.getuser()
    assert LanDiscovery().get_user() == getpass.getuser()


def test_sudo_user_is_saved_and_loaded(tmp_path: Path):
    cfg = InstallConfig.create_starter()
    cfg.set_sudo_user(_other_user())
    assert cfg.get_sudo_user() == _other_user()
    path = tmp_path / "rueckgrat_config.json"
    cfg.save_file(path)
    saved = json.loads(path.read_text())
    assert saved["sudo_user"] == _other_user()
    assert saved["users"] == []   # the default hub users are untouched
    loaded = InstallConfig.load_file(path)
    assert loaded.get_sudo_user() == _other_user()

    # the default user is saved too, so the file records which user it is for
    default_cfg = InstallConfig.create_starter()
    assert json.loads(default_cfg.to_json())["sudo_user"] == getpass.getuser()
    # setting the default again keeps it the default
    loaded.set_sudo_user(getpass.getuser())
    assert loaded.get_sudo_user() == getpass.getuser()


def test_discovery_ssh_uses_configured_user_even_if_different(monkeypatch, tmp_path: Path):
    commands: list[list[str]] = []

    class Result:
        stdout = "name=other\nsudo=yes\nrsync=yes\n"

    def fake_run(cmd, **kwargs):
        commands.append(list(cmd))
        return Result()

    monkeypatch.setattr("app.model.lan_discovery.subprocess.run", fake_run)
    discovery = LanDiscovery()
    discovery.set_user(_other_user())
    host = discovery.probe_ssh("192.168.2.40", tmp_path / "known_hosts")
    assert host.get_name() == "other"
    assert len(commands) == 1
    cmd = commands[0]
    assert cmd[0] == "ssh"
    assert f"User={_other_user()}" in cmd
    assert f"User={getpass.getuser()}" not in cmd
    assert "BatchMode=yes" in cmd


def _walk(control):
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if isinstance(content, ft.Control):
        yield from _walk(content)


def _user_field(panel: DiscoveryPanel) -> ft.TextField:
    rows = [c for c in _walk(panel) if isinstance(c, DescribedSettingRow) and c.get_control().label == "User"]
    assert len(rows) == 1
    assert rows[0].get_control().width == DescribedSettingRow.FIELD_WIDTH == 420
    assert "install.sh -u" in rows[0].controls[-1].value
    return rows[0].get_control()


class _Event:
    def __init__(self, control):
        self.control = control


def test_user_field_changes_configuration_and_next_discovery():
    import copy

    from flet.controls.base_control import BaseControl
    from flet.controls.object_patch import ObjectPatch

    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    editor = ConfigEditorView(InstallConfig.create_starter(registry), registry, on_toggle_theme=lambda: None)
    editor._selected = ConfigEditorView.NAV_DISCOVERY
    editor._refresh_content()
    panel = editor._content_host.content
    assert isinstance(panel, DiscoveryPanel)
    field = _user_field(panel)
    assert field.value == getpass.getuser()

    before = copy.deepcopy(editor)
    field.value = _other_user()
    field.on_change(_Event(field))
    assert editor.get_config().get_sudo_user() == _other_user()
    assert editor._discovery.get_user() == _other_user()
    assert editor._unsaved_changes
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)

    # New: back to the user the application was started with
    editor._config = InstallConfig.create_starter(registry)
    editor._sync_discovery_user()
    assert editor._discovery.get_user() == getpass.getuser()
    editor._refresh_content()
    assert _user_field(editor._content_host.content).value == getpass.getuser()

    # Open: the user saved in the file
    loaded = InstallConfig.from_dict({"hosts": [], "sudo_user": _other_user()})
    editor._config = loaded
    editor._sync_discovery_user()
    editor._refresh_content()
    assert editor._discovery.get_user() == _other_user()
    assert _user_field(editor._content_host.content).value == _other_user()
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)
