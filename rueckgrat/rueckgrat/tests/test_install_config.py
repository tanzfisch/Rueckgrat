"""Unit tests for the Rückgrat installation configuration model, validation, install.sh jq compatibility, and UI."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from rueckgrat_client.ui import theme

from app.model.cloudflare_config import CloudflareConfig
from app.model.default_user_config import DefaultUserConfig
from app.model.host_config import HostConfig
from app.model.hub_config import HubConfig
from app.model.install_config import InstallConfig
from app.model.model_registry import ModelRegistry
from app.model.node_config import NodeConfig
from app.model.node_service_config import NodeServiceConfig
from app.model.surveillance_client_config import SurveillanceClientConfig
from app.ui.config_editor_view import ConfigEditorView
from app.ui.extras_panel import ExtrasPanel
from app.ui.host_editor_panel import HostEditorPanel
from app.ui.summary_panel import SummaryPanel

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_EXAMPLE = REPO_ROOT / "rueckgrat" / "config" / "config_example.json"


def test_model_registry_loads_llm_models():
    registry = ModelRegistry.load()
    assert registry.is_loaded()
    models = registry.list_llm_models()
    assert NodeServiceConfig.DEFAULT_LLAMA_MODEL in models
    assert NodeServiceConfig.DEFAULT_INSTRUCT_MODEL in models
    defaults = registry.get_llama_defaults(NodeServiceConfig.DEFAULT_LLAMA_MODEL)
    assert defaults["max_context"] == 16384


def test_load_config_example_and_round_trip(tmp_path: Path):
    registry = ModelRegistry.load()
    cfg = InstallConfig.load_file(CONFIG_EXAMPLE, registry)

    hosts = cfg.get_hosts()
    assert len(hosts) == 3
    assert hosts[0].get_addr() == "192.168.2.39"
    assert hosts[0].get_models_dir() == "/media/martin/data1/models"
    assert hosts[0].has_hub()
    assert hosts[0].has_node()
    assert hosts[0].is_chat_enabled()
    assert not hosts[0].has_surveillance()

    assert hosts[0].get_hub().get_signup_mode() == "open"
    assert hosts[0].get_node().has_service(NodeServiceConfig.TEXT_TO_TEXT)
    assert hosts[0].get_node().has_service(NodeServiceConfig.TEXT_TO_INSTRUCT)
    assert hosts[0].get_node().has_service(NodeServiceConfig.SPEECH_TO_TEXT)
    assert hosts[0].get_node().has_service(NodeServiceConfig.TEXT_TO_EMBEDDING)

    assert hosts[1].get_node().get_service(NodeServiceConfig.TEXT_TO_SPEECH).get_model() == "chatterbox_multilingual"
    assert hosts[1].get_node().has_service(NodeServiceConfig.TEXT_TO_DECISION)
    assert hosts[2].get_node().has_service(NodeServiceConfig.TEXT_TO_IMAGE)

    assert not cfg.get_cloudflare().is_enabled()
    assert [u.get_name() for u in cfg.get_users()] == ["user1", "user2", "user3"]
    assert cfg.is_chat_apk_enabled() is True

    out_path = tmp_path / "roundtrip.json"
    cfg.save_file(out_path)
    reloaded = InstallConfig.load_file(out_path, registry)
    assert reloaded.to_dict() == cfg.to_dict()


def test_full_config_round_trip_and_secret_masking(tmp_path: Path):
    registry = ModelRegistry.load()
    hub = HubConfig(
        port=14223,
        signup_mode="invite",
        secret_key=HubConfig.generate_secret_key(),
        fetch_allow="192.168.2.0/24",
        nomad_url="192.168.2.158:8080/some/path",
        file_share_kind="smb",
        file_share_exclude=".venv, node_modules",
        smb_port=4450,
    )
    assert hub.get_nomad_url() == "http://192.168.2.158:8080"
    assert hub.get_file_share_exclude() == ".venv,node_modules"

    node = NodeConfig(port=7346)
    for svc_type in NodeServiceConfig.ALL_TYPES:
        node.set_service_enabled(svc_type, True, registry)

    host = HostConfig(
        addr="192.168.2.39",
        models_dir="/var/lib/Rueckgrat/models",
        node=node,
        hub=hub,
        chat_enabled=True,
        surveillance=SurveillanceClientConfig(hub_host="rueckgrat.hub", hub_port=443),
    )
    cf = CloudflareConfig(
        enabled=True,
        addr="192.168.2.177",
        hub_addr="192.168.2.39",
        hub_port=14223,
        token="cf-test-token-value",
    )
    cfg = InstallConfig(
        hosts=[host],
        cloudflare=cf,
        users=[
            DefaultUserConfig(name="martin", email="martin@example.com"),
            DefaultUserConfig(name="guest", email=None),
        ],
        hf_token="hf_test_token_123",
        chat_apk=True,
    )

    issues = cfg.validate(registry)
    assert issues == []

    target = tmp_path / "full.json"
    cfg.save_file(target)
    reloaded = InstallConfig.load_file(target, registry)
    assert reloaded.to_dict() == cfg.to_dict()

    # Secrets masked in preview, preserved on disk
    masked = reloaded.to_dict(mask_secrets=True)
    assert masked["hf_token"] == "********"
    assert masked["cloudflare"]["token"] == "********"
    assert masked["hosts"][0]["hub"]["secret_key"] == "********"

    raw = json.loads(target.read_text(encoding="utf-8"))
    assert raw["hf_token"] == "hf_test_token_123"
    assert raw["cloudflare"]["token"] == "cf-test-token-value"
    assert raw["hosts"][0]["hub"]["file_share"] == {
        "kind": "smb",
        "exclude": ".venv,node_modules",
        "port": 4450,
    }


def test_legacy_modules_and_node_hf_token_loading():
    legacy = {
        "hosts": [
            {
                "addr": "192.168.2.10",
                "node": {
                    "port": 7346,
                    "hf_token": "hf_legacy_123",
                    "modules": [
                        {"type": "text_to_image"},
                        {"type": "camera_relay"},
                    ],
                },
            }
        ],
        "cloudflare": {"enabled": False},
        "users": [],
    }
    cfg = InstallConfig.from_dict(legacy)
    assert cfg.get_hf_token() == "hf_legacy_123"
    node = cfg.get_hosts()[0].get_node()
    assert node.has_service(NodeServiceConfig.TEXT_TO_IMAGE)
    assert node.has_service(NodeServiceConfig.CAMERA_RELAY)
    serialized = cfg.to_dict()
    assert serialized["hf_token"] == "hf_legacy_123"
    assert len(serialized["hosts"][0]["node"]["services"]) == 2


def test_validation_catches_errors_and_warnings():
    registry = ModelRegistry.load()

    # A new configuration has no hosts, validation asks for one
    starter = InstallConfig.create_starter(registry)
    assert starter.get_hosts() == []
    assert any(i.is_error() and i.get_message() == "Add at least one host." for i in starter.validate(registry))

    # Empty hosts
    empty_cfg = InstallConfig()
    assert any(i.is_error() for i in empty_cfg.validate(registry))

    # Duplicate hosts, invalid IP, no LLM, hub without secret key, cloudflare without token
    h1 = HostConfig(addr="192.168.2.39", hub=HubConfig(port=14223, secret_key="", maintenance_start="25:99"))
    h2 = HostConfig(addr="192.168.2.39", node=NodeConfig(port=7346, services=[NodeServiceConfig(NodeServiceConfig.TEXT_TO_IMAGE)]))
    h3 = HostConfig(addr="999.1.1.1")
    cf = CloudflareConfig(enabled=True, addr="not-an-ip", hub_addr="192.168.2.39", hub_port=14223, token="")
    cfg = InstallConfig(
        hosts=[h1, h2, h3],
        cloudflare=cf,
        users=[DefaultUserConfig("alice"), DefaultUserConfig("alice")],
        hf_token="bad token with spaces",
    )
    issues = cfg.validate(registry)
    errors = [i.get_message() for i in issues if i.is_error()]
    warnings = [i.get_message() for i in issues if i.is_warning()]

    assert any("Duplicate host address" in m for m in errors)
    assert any("Invalid IPv4 address" in m for m in errors)
    assert any("Maintenance start must be HH:MM" in m for m in errors)
    assert any("Cloudflare tunnel token cannot be empty" in m for m in errors)
    assert any("Duplicate default user" in m for m in errors)
    assert any("Hugging Face token" in m for m in errors)
    assert any("No host runs text_to_text" in m for m in warnings)
    assert any("Hub secret key is empty" in m for m in warnings)


def test_port_collision_validation():
    h = HostConfig(
        addr="192.168.2.50",
        hub=HubConfig(port=7346, secret_key=HubConfig.generate_secret_key()),
        node=NodeConfig(
            port=7346,
            services=[
                NodeServiceConfig(NodeServiceConfig.TEXT_TO_TEXT, port=8080),
                NodeServiceConfig(NodeServiceConfig.TEXT_TO_INSTRUCT, port=8080),
            ],
        ),
    )
    issues = InstallConfig(hosts=[h]).validate()
    errors = [i.get_message() for i in issues if i.is_error()]
    assert any("Hub and Node cannot share the same port" in m for m in errors)
    assert any("Port 8080 is used by both" in m for m in errors)


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq not installed")
def test_generated_json_matches_install_sh_jq_queries(tmp_path: Path):
    """Runs the exact jq expressions from install.sh against a generated config file."""
    registry = ModelRegistry.load()
    cfg = InstallConfig.create_starter(registry)
    host = HostConfig(addr="192.168.1.100")
    hub = host.set_hub_enabled(True)
    hub.set_secret_key(hub.generate_secret_key())
    node = host.set_node_enabled(True)
    node.set_service_enabled(NodeServiceConfig.TEXT_TO_TEXT, True, registry)
    host.set_chat_enabled(True)
    cfg.add_host(host)
    cfg.add_user(DefaultUserConfig("martin", None))
    cfg.set_hf_token("hf_valid_token_abc")
    cfg.set_chat_apk_enabled(True)
    out = tmp_path / "infrastructure.json"
    cfg.save_file(out)

    def run_jq(expr: str) -> str:
        proc = subprocess.run(["jq", "-r", expr, str(out)], capture_output=True, text=True, check=True)
        return proc.stdout.strip()

    # Exact queries from install.sh
    assert run_jq("[.hosts[].addr] | length == (unique | length)") == "true"
    assert run_jq('any(.hosts[]; any(.node.services[]?; .type == "text_to_text"))') == "true"
    assert run_jq("[.hosts[]? | select(.hub != null) | .addr] | first // empty") == "192.168.1.100"
    assert run_jq(".hosts[0].hub.port") == "14223"
    assert run_jq(".hosts[0].hub.signup_mode") == "invite"
    assert run_jq(".hosts[0].hub.maintenance.start") == "02:00"
    assert run_jq(".hosts[0].hub.tasks.max") == "20"
    assert run_jq('.hosts[0].hub.file_share.kind // "none"') == "none"
    assert run_jq(".hosts[0].node.port") == "7346"
    assert run_jq(".hosts[0].node.services[0].type") == "text_to_text"
    assert run_jq(".hosts[0].node.services[0].port") == "8080"
    assert run_jq(".cloudflare.enabled") == "false"
    assert run_jq("[.users[].name] | join(\", \")") == "martin"
    assert run_jq(".hf_token // empty") == "hf_valid_token_abc"
    assert run_jq(".chat_apk // false") == "true"


def test_ui_views_construct_headlessly():
    """Constructs all UI panels without opening a desktop window."""
    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = InstallConfig(hosts=[HostConfig()])

    host_panel = HostEditorPanel(cfg.get_hosts()[0], registry, on_change=lambda: None, on_remove=lambda: None)
    assert len(host_panel.controls) == 4

    extras_panel = ExtrasPanel(cfg, on_change=lambda: None)
    assert len(extras_panel.controls) == 3

    summary_panel = SummaryPanel(cfg, registry, Path("/tmp/test.json"), on_save=lambda: None, on_save_as=lambda: None)
    assert len(summary_panel.controls) == 3

    editor = ConfigEditorView(cfg, registry, on_toggle_theme=lambda: None, initial_path=Path("/tmp/test.json"))
    assert len(editor.controls) == 2


def test_add_host_update_can_be_compared_by_flet():
    """Adding a host and updating the view must not break Flet's change tracking.

    ConfigEditorView is a Flet control. Flet keeps its own changed-field record in
    ``_dirty``, so the view must not store its unsaved-changes flag under that name.
    """
    import copy

    import flet as ft
    from flet.controls.base_control import BaseControl
    from flet.controls.object_patch import ObjectPatch

    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = InstallConfig.create_starter(registry)
    editor = ConfigEditorView(cfg, registry, on_toggle_theme=lambda: None)
    before = copy.deepcopy(editor)

    # Same steps as the Add host button, without the final update that needs a page.
    editor.get_config().add_host(HostConfig())
    editor._unsaved_changes = True
    editor._selected = len(editor.get_config().get_hosts()) - 1
    editor._update_header_labels()
    editor._refresh_sidebar()
    editor._refresh_content()

    assert len(editor.get_config().get_hosts()) == 1
    assert isinstance(editor._dirty, dict)
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)
    ObjectPatch.from_diff(editor, editor, control_cls=BaseControl)
    assert isinstance(ft.Column()._dirty, dict)


def test_top_level_installation_tab_holds_config_editor():
    """#311 the top-level tabs start with "Installation", which holds the configuration editor."""
    import copy

    from flet.controls.base_control import BaseControl
    from flet.controls.material.tabs import TabBar, TabBarView, Tabs
    from flet.controls.object_patch import ObjectPatch

    from app.ui.rueckgrat_tabs_view import RueckgratTabsView

    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = InstallConfig.create_starter(registry)
    editor = ConfigEditorView(cfg, registry, on_toggle_theme=lambda: None)
    view = RueckgratTabsView(editor)

    tabs = view.controls[0]
    assert isinstance(tabs, Tabs)
    tab_bar, tab_view = tabs.content.controls
    assert isinstance(tab_bar, TabBar) and isinstance(tab_view, TabBarView)
    assert [tab.label for tab in tab_bar.tabs] == ["Installation"]
    assert view.get_tab_labels() == ["Installation"]
    assert tab_view.controls[0] is editor
    assert view.get_installation_editor() is editor

    before = copy.deepcopy(view)
    # Add host inside the editor, then a theme rebuild and a later top-level tab.
    editor.get_config().add_host(HostConfig())
    editor._unsaved_changes = True
    editor._selected = len(editor.get_config().get_hosts()) - 1
    editor._update_header_labels()
    editor._refresh_sidebar()
    editor._refresh_content()
    ObjectPatch.from_diff(before, view, control_cls=BaseControl)

    # rebuild_for_theme() calls update() on the mounted editor, so rebuild the layout the same way without a page.
    editor._build_layout()
    view._build_layout()
    ObjectPatch.from_diff(before, view, control_cls=BaseControl)
    assert view.controls[0].content.controls[1].controls[0] is editor

    import flet as ft
    view.add_tab("Later", ft.Text("later"))
    ObjectPatch.from_diff(before, view, control_cls=BaseControl)
    tab_bar, tab_view = view.controls[0].content.controls
    assert [tab.label for tab in tab_bar.tabs] == ["Installation", "Later"]
    assert tab_view.controls[0] is editor
    assert isinstance(view._dirty, dict)


def test_meilisearch_port_defaults_to_8600_and_is_saved_only_when_changed():
    hub = HubConfig(nomad_url="http://192.168.2.158:8080")
    assert hub.get_meilisearch_port() == 8600
    assert "meilisearch_port" not in hub.to_dict()
    hub.set_meilisearch_port(8700)
    assert hub.to_dict()["meilisearch_port"] == 8700
    assert HubConfig.from_dict(hub.to_dict()).get_meilisearch_port() == 8700
    assert HubConfig.from_dict({"nomad_url": "http://192.168.2.158:8080"}).get_meilisearch_port() == 8600
    hub.set_meilisearch_port(0)
    assert any("Meilisearch port" in repr(vars(i)) for i in hub.validate("host"))
