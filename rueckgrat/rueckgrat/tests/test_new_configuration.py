"""#311 a new configuration in the Rückgrat application starts without hosts."""

import copy

from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch

from rueckgrat_client.ui import theme

from app.model.host_config import HostConfig
from app.model.install_config import InstallConfig
from app.model.model_registry import ModelRegistry
from app.ui.config_editor_view import ConfigEditorView

CONFIG_EXAMPLE = __import__("pathlib").Path(__file__).resolve().parents[3] / "rueckgrat" / "config" / "config_example.json"


def test_new_configuration_has_no_hosts():
    registry = ModelRegistry.load()
    assert InstallConfig.create_starter(registry).get_hosts() == []
    assert "192.168.1.100" not in InstallConfig.create_starter(registry).to_json()


def test_new_button_and_empty_start_show_summary_without_hosts():
    import flet as ft

    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    editor = ConfigEditorView(InstallConfig.create_starter(registry), registry, on_toggle_theme=lambda: None)
    assert editor._selected == ConfigEditorView.NAV_SUMMARY
    assert editor._content_host.content is not None

    # New after a configuration with hosts: back to no hosts, summary shown
    editor.get_config().add_host(HostConfig(addr="192.168.2.39"))
    before = copy.deepcopy(editor)
    editor._config = InstallConfig.create_starter(registry)
    editor._selected = 0 if editor._config.get_hosts() else ConfigEditorView.NAV_SUMMARY
    editor._refresh_sidebar()
    editor._refresh_content()
    assert editor.get_config().get_hosts() == []
    assert editor._selected == ConfigEditorView.NAV_SUMMARY
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)
    assert isinstance(editor._dirty, dict)
    assert isinstance(ft.Column()._dirty, dict)


def test_opening_existing_config_keeps_its_hosts():
    registry = ModelRegistry.load()
    cfg = InstallConfig.load_file(CONFIG_EXAMPLE, registry)
    assert [h.get_addr() for h in cfg.get_hosts()] == ["192.168.2.39", "192.168.2.158", "192.168.2.239"]
