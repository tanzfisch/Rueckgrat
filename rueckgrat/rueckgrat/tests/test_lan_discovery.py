"""#311 LAN discovery of the Rückgrat application, with fakes instead of scanning the network."""

import copy

import flet as ft
from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch

from rueckgrat_client.ui import theme

from app.model.discovered_host import DiscoveredHost
from app.model.install_config import InstallConfig
from app.model.lan_discovery import LanDiscovery
from app.model.model_registry import ModelRegistry
from app.ui.config_editor_view import ConfigEditorView
from app.ui.described_setting_row import DescribedSettingRow
from app.ui.discovery_panel import DiscoveryPanel

PROBE_OK = "name=nomad\nsudo=yes\nrsync=yes\nrunning=3\ninstalled=yes\nlisten=445:smbd,14223:rueckgrat_caddy\n"


def _host(addr: str, output: str, local: bool = False) -> DiscoveredHost:
    host = DiscoveredHost(addr)
    host.set_local(local)
    host.read_probe_output(output)
    return host


def test_discovered_host_reads_probe_and_decides_usability():
    host = _host("192.168.2.158", PROBE_OK)
    assert host.is_reachable() and host.is_usable()
    assert host.get_name() == "nomad"
    assert host.is_installed() and host.get_running_containers() == 3
    assert host.get_smb_port_holder() == "smbd"
    assert "Rückgrat installed (3 containers running)" in host.get_notes()

    assert _host("192.168.2.5", "").get_unusable_reason() == "no ssh key login"
    assert _host("192.168.2.6", "name=a\nsudo=no\nrsync=yes\n").get_unusable_reason() == "no sudo rights"
    assert _host("192.168.2.7", "name=a\nsudo=password\nrsync=no\n").get_unusable_reason() == "rsync missing"
    # this machine needs no rsync, install.sh installs there without copying
    assert _host("192.168.2.39", "name=a\nsudo=password\nrsync=no\n", local=True).is_usable()
    assert _host("192.168.2.8", "name=a\nsudo=yes\nrsync=yes\nlisten=445:rueckgrat_smb\n").get_smb_port_holder() is None


def test_lan_discovery_subnets_and_ranges():
    ip_output = (
        "2: enp3s0    inet 192.168.2.39/24 brd 192.168.2.255 scope global enp3s0\n"
        "3: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\n"
        "4: wg0    inet 10.9.0.2/8 scope global wg0\n"
        "5: wlan0    inet 10.1.2.3/16 brd 10.1.255.255 scope global wlan0\n"
    )
    assert LanDiscovery.parse_subnets(ip_output) == ["10.1.2.3/16", "192.168.2.39/24"]
    hosts = LanDiscovery.subnet_hosts("192.168.2.39/24")
    assert len(hosts) == 254 and hosts[0] == "192.168.2.1" and hosts[-1] == "192.168.2.254"
    assert str(LanDiscovery.scan_network("10.1.2.3/16")) == "10.1.2.0/24"
    assert LanDiscovery.subnet_hosts("192.168.2.39/31") == []


class FakeLanDiscovery(LanDiscovery):
    """Discovery whose network access is replaced by fixed answers."""

    def __init__(self):
        super().__init__(user="martin")
        self.probed: list[str] = []

    def find_subnets(self) -> list[str]:
        return ["192.168.2.39/29"]

    def find_ssh_hosts(self, subnets: list[str]) -> list[str]:
        assert subnets == ["192.168.2.39/29"]
        return ["192.168.2.40", "192.168.2.41"]

    def probe_local(self, addr: str) -> DiscoveredHost:
        self.probed.append(addr)
        return _host(addr, "name=debian\nsudo=yes\nrsync=yes\nrunning=0\ninstalled=no\n", local=True)

    def probe_ssh(self, addr, known_hosts) -> DiscoveredHost:
        self.probed.append(addr)
        if addr == "192.168.2.40":
            return _host(addr, PROBE_OK)
        return _host(addr, "")


def test_discover_checks_this_machine_directly_and_sorts_hosts():
    discovery = FakeLanDiscovery()
    hosts = discovery.discover()
    assert [h.get_addr() for h in hosts] == ["192.168.2.39", "192.168.2.40", "192.168.2.41"]
    assert hosts[0].is_local() and hosts[0].is_usable()
    assert hosts[1].is_usable()
    assert not hosts[2].is_reachable() and hosts[2].get_unusable_reason() == "no ssh key login"
    assert sorted(discovery.probed) == ["192.168.2.39", "192.168.2.40", "192.168.2.41"]
    assert discovery.get_ssh_host_count() == 2


def select_discovery(editor: ConfigEditorView) -> None:
    # _select() without its page check, which needs the view to be on a page
    editor._selected = ConfigEditorView.NAV_DISCOVERY
    editor._refresh_sidebar()
    editor._refresh_content()


def _walk(control):
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if isinstance(content, ft.Control):
        yield from _walk(content)


def test_discovery_page_lists_hosts_and_adds_one_to_the_configuration():
    theme.set_mode(theme.DARK)
    registry = ModelRegistry.load()
    cfg = InstallConfig.create_starter(registry)
    discovery = FakeLanDiscovery()
    editor = ConfigEditorView(cfg, registry, on_toggle_theme=lambda: None, discovery=discovery)

    select_discovery(editor)
    panel = editor._content_host.content
    assert isinstance(panel, DiscoveryPanel)
    titles = [c for c in _walk(editor._sidebar_col) if isinstance(c, ft.Text)]
    assert "Discovery" in [t.value for t in titles]

    panel._hosts = discovery.discover()
    panel._scanned = True
    panel.refresh_configured()
    rows = [c for c in _walk(panel) if isinstance(c, DescribedSettingRow) and c.get_control().label == "Host"]
    assert [r.get_control().value for r in rows] == [
        "192.168.2.39  debian", "192.168.2.40  nomad", "192.168.2.41",
    ]
    for row in rows:
        assert row.get_control().width == DescribedSettingRow.FIELD_WIDTH == 420
    add_buttons = [[b for b in r.controls[1:-1] if isinstance(b, ft.OutlinedButton)] for r in rows]
    assert [len(b) for b in add_buttons] == [1, 1, 1]
    assert [b[0].content for b in add_buttons] == ["Add host", "Add host", "Set up SSH key"]   # no key login: offer key setup
    assert "No ssh key login" in rows[2].controls[-1].value

    before = copy.deepcopy(editor)
    add_buttons[1][0].on_click(None)
    hosts = editor.get_config().get_hosts()
    assert len(hosts) == 1 and hosts[0].get_addr() == "192.168.2.40"
    # stays on the Discovery page, the results stay visible
    assert editor._selected == ConfigEditorView.NAV_DISCOVERY
    assert isinstance(editor._content_host.content, DiscoveryPanel)
    sidebar_texts = [c.value for c in _walk(editor._sidebar_col) if isinstance(c, ft.Text)]
    assert "192.168.2.40" in sidebar_texts
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)

    # the added host shows as already in the configuration
    rows = [c for c in _walk(editor._content_host.content) if isinstance(c, DescribedSettingRow) and c.get_control().label == "Host"]
    assert len(rows) == 3
    assert rows[1].controls[-1].value.startswith("Already in the configuration")
    buttons = [b for b in rows[1].controls[1:-1] if isinstance(b, ft.OutlinedButton)]
    assert buttons[0].disabled
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)
    editor._build_layout()  # rebuild_for_theme() without its page update
    ObjectPatch.from_diff(before, editor, control_cls=BaseControl)
