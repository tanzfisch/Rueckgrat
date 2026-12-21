"""#311 the Installation tab lays out its settings like the alarm settings: key and value on the left, description on the right."""

import copy

import flet as ft
from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch

from rueckgrat_client.ui import theme

from app.model.host_config import HostConfig
from app.model.install_config import InstallConfig
from app.model.model_registry import ModelRegistry
from app.model.node_service_config import NodeServiceConfig
from app.ui.described_setting_row import DescribedSettingRow
from app.ui.extras_panel import ExtrasPanel
from app.ui.host_editor_panel import HostEditorPanel


def _walk(control):
    yield control
    for name in ("controls",):
        for child in getattr(control, name, None) or []:
            yield from _walk(child)
    content = getattr(control, "content", None)
    if isinstance(content, ft.Control):
        yield from _walk(content)


def _full_config(registry: ModelRegistry) -> InstallConfig:
    cfg = InstallConfig(hosts=[HostConfig()])
    host = cfg.get_hosts()[0]
    host.set_hub_enabled(True)
    host.set_node_enabled(True)
    host.get_hub().set_file_share_kind("smb")
    node = host.get_node()
    for svc_type in NodeServiceConfig.ALL_TYPES:
        node.set_service_enabled(svc_type, True, registry)
    host.set_chat_enabled(True)
    host.set_surveillance_enabled(True)
    cfg.get_cloudflare().set_enabled(True)
    return cfg


def test_described_setting_row_matches_alarm_settings_layout():
    field = ft.TextField(label="Hub port", value="14223")
    row = DescribedSettingRow(field, "Port the hub listens on.")
    assert row.get_control() is field
    assert field.width == DescribedSettingRow.FIELD_WIDTH == 420
    assert row.controls[0] is field
    description = row.controls[-1]
    assert isinstance(description, ft.Text) and description.value == "Port the hub listens on."
    assert description.expand and description.size == 12 and description.color == ft.Colors.GREY_500
    assert row.spacing == 12
    assert row.vertical_alignment == ft.CrossAxisAlignment.CENTER


def test_installation_settings_are_described_rows():
    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = _full_config(registry)

    host_panel = HostEditorPanel(cfg.get_hosts()[0], registry, on_change=lambda: None, on_remove=lambda: None)
    extras_panel = ExtrasPanel(cfg, on_change=lambda: None)

    for panel in (host_panel, extras_panel):
        rows = [c for c in _walk(panel) if isinstance(c, DescribedSettingRow)]
        assert rows, type(panel).__name__
        inside = {id(c) for row in rows for c in _walk(row)}
        # every value control sits in a described row
        for control in _walk(panel):
            if isinstance(control, (ft.TextField, ft.Dropdown, ft.Switch, ft.Checkbox)):
                assert id(control) in inside, getattr(control, "label", control)
                if isinstance(control, (ft.Switch, ft.Checkbox)):
                    # no width on switches and check boxes: a width scales them up
                    assert control.width is None, control.label
                else:
                    assert control.width == DescribedSettingRow.FIELD_WIDTH
        for row in rows:
            description = row.controls[-1]
            assert isinstance(description, ft.Text) and description.value.strip()

    host_rows = [c for c in _walk(host_panel) if isinstance(c, DescribedSettingRow)]
    labels = {row.get_control().label for row in host_rows}
    for expected in ("Host IPv4 address", "Models directory", "Hub port", "Signup mode", "Nightly batch", "Node port",
                     "max_context", "gpu_layers", "TTS model", "Parallel workers", "Surveillance hub host"):
        assert expected in labels, expected
    extras_labels = {c.get_control().label for c in _walk(extras_panel) if isinstance(c, DescribedSettingRow)}
    for expected in ("Cloudflare node IPv4 address", "Target Hub port", "User name", "Hugging Face token", "Android APK"):
        assert expected in extras_labels, expected


def test_described_rows_rebuild_can_be_compared_by_flet():
    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = _full_config(registry)
    host_panel = HostEditorPanel(cfg.get_hosts()[0], registry, on_change=lambda: None, on_remove=lambda: None)
    extras_panel = ExtrasPanel(cfg, on_change=lambda: None)
    before_host = copy.deepcopy(host_panel)
    before_extras = copy.deepcopy(extras_panel)

    host = cfg.get_hosts()[0]
    host.get_hub().set_file_share_kind("webdav")
    host.get_node().set_service_enabled(NodeServiceConfig.TEXT_TO_TEXT, False, registry)
    host.set_surveillance_enabled(False)
    host_panel._rebuild()
    cfg.get_cloudflare().set_enabled(False)
    extras_panel._rebuild()

    ObjectPatch.from_diff(before_host, host_panel, control_cls=BaseControl)
    ObjectPatch.from_diff(before_extras, extras_panel, control_cls=BaseControl)
    assert isinstance(host_panel._dirty, dict) and isinstance(extras_panel._dirty, dict)


def test_switches_and_checkboxes_keep_normal_size_in_same_left_column():
    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = _full_config(registry)
    host_panel = HostEditorPanel(cfg.get_hosts()[0], registry, on_change=lambda: None, on_remove=lambda: None)
    extras_panel = ExtrasPanel(cfg, on_change=lambda: None)

    toggles = {}
    for panel in (host_panel, extras_panel):
        for row in (c for c in _walk(panel) if isinstance(c, DescribedSettingRow)):
            control = row.get_control()
            left = row.get_left()
            assert row.controls[0] is left
            if isinstance(control, (ft.Switch, ft.Checkbox)):
                toggles[control.label] = row
                assert control.width is None and control.scale is None
                assert isinstance(left, ft.Container) and left.content is control
                assert left.width == DescribedSettingRow.FIELD_WIDTH
                assert left.alignment == ft.Alignment.CENTER_LEFT
                assert control.label_position == ft.LabelPosition.RIGHT
            else:
                assert left is control and control.width == DescribedSettingRow.FIELD_WIDTH

    for label in ("Run Rückgrat Hub", "Run Rückgrat Node", "Install Rückgrat Chat", "Install Rückgrat Surveillance",
                  "Cloudflare tunnel", "Android APK"):
        assert label in toggles, label
    for svc_type in NodeServiceConfig.ALL_TYPES:
        assert NodeServiceConfig.LABELS[svc_type] in toggles
