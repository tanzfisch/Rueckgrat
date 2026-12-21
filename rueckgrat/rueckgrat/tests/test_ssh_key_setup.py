"""#311 Set up SSH key on the Discovery page, inside the app. Fakes only: no key is installed anywhere."""

import asyncio
import os
import subprocess
import stat
import sys
from pathlib import Path

REAL_RUN = subprocess.run  # the fake replaces subprocess.run, the helper is run for real

import flet as ft

from rueckgrat_client.ui import theme

from app.model.discovered_host import DiscoveredHost
from app.model.install_config import InstallConfig
from app.model.lan_discovery import LanDiscovery
from app.model.model_registry import ModelRegistry
from app.model.ssh_key_setup import SshKeySetup
from app.ui.config_editor_view import ConfigEditorView
from app.ui.described_setting_row import DescribedSettingRow
from app.ui.discovery_panel import DiscoveryPanel
from app.ui.ssh_key_setup_dialog import SshKeySetupDialog


def _host(addr: str, output: str = "", changed: bool = False) -> DiscoveredHost:
    host = DiscoveredHost(addr)
    host.read_probe_output(output)
    host.set_host_key_changed(changed)
    return host


def test_key_setup_offered_only_for_missing_key_login():
    assert _host("192.168.2.1").needs_ssh_key_setup()
    assert not _host("192.168.2.2", changed=True).needs_ssh_key_setup()
    changed = _host("192.168.2.2", changed=True)
    assert changed.get_unusable_reason() == "ssh host key changed"
    assert "ssh-keygen -R 192.168.2.2" in " ".join(changed.get_notes())
    assert not _host("192.168.2.3", "name=a\nsudo=yes\nrsync=yes\n").needs_ssh_key_setup()
    assert LanDiscovery.is_host_key_changed("@@@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @@@")
    assert LanDiscovery.is_host_key_changed("Host key verification failed.")
    assert not LanDiscovery.is_host_key_changed("Permission denied (publickey,password).")


def test_probe_marks_changed_host_key(monkeypatch, tmp_path: Path):
    class Result:
        stdout = ""
        stderr = "Host key verification failed.\n"

    monkeypatch.setattr("app.model.lan_discovery.subprocess.run", lambda *a, **k: Result())
    host = LanDiscovery(user="martin").probe_ssh("192.168.2.2", tmp_path / "known_hosts")
    assert host.has_host_key_changed() and not host.needs_ssh_key_setup()


def test_askpass_helper_reads_password_from_fifo():
    import tempfile

    d = Path(tempfile.mkdtemp(prefix="rueckgrat-askpass-test-"))
    try:
        fifo = d / "password"
        os.mkfifo(fifo, 0o600)
        fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
        os.write(fd, b"pw-from-fifo\n")
        env = dict(os.environ, RUECKGRAT_ASKPASS_FIFO=str(fifo))
        helper = Path(__file__).resolve().parents[1] / "app" / "model" / "ssh_key_setup.py"
        out = subprocess.run([sys.executable, str(helper), "Password:"], env=env, capture_output=True)
        os.close(fd)
        assert out.stdout == b"pw-from-fifo\n"
        assert out.returncode == 0
    finally:
        import shutil
        shutil.rmtree(d)


def test_install_key_passes_password_through_pipe_not_command_line(monkeypatch):
    setup = SshKeySetup()
    monkeypatch.setattr(setup, "ensure_local_key", lambda: "")
    monkeypatch.setattr("app.model.ssh_key_setup.shutil.which", lambda name: "/usr/bin/ssh-copy-id")
    seen = {}

    def fake_run(cmd, **kwargs):
        fifo = Path(kwargs["env"][SshKeySetup.ASKPASS_FIFO_ENV])
        seen["fifo_is_fifo"] = stat.S_ISFIFO(fifo.stat().st_mode)
        seen["dir_mode"] = fifo.parent.stat().st_mode & 0o777
        seen["cmd"] = list(cmd)
        # ssh runs the askpass program itself, so it must be executable
        seen["askpass_path"] = kwargs["env"]["SSH_ASKPASS"]
        seen["executable"] = os.access(seen["askpass_path"], os.X_OK)
        seen["wrapper_text"] = Path(seen["askpass_path"]).read_text()
        # run the askpass program without inheriting any pipe, as ssh starts it
        seen["helper_output"] = REAL_RUN([seen["askpass_path"], "Password:"], env=kwargs["env"],
                                         close_fds=True, capture_output=True).stdout
        seen["env_values"] = list(kwargs["env"].values())
        seen["askpass"] = kwargs["env"]["SSH_ASKPASS"]

        class Result:
            returncode = 0
            stderr = ""
        return Result()

    monkeypatch.setattr("app.model.ssh_key_setup.subprocess.run", fake_run)
    result, _ = setup.install_key("other", "192.168.2.1", "s3cret pw")
    assert result == SshKeySetup.OK
    assert seen["helper_output"] == b"s3cret pw\n"   # read by the askpass program, as ssh runs it
    assert seen["fifo_is_fifo"] and seen["dir_mode"] == 0o700
    assert not any("s3cret" in part for part in seen["cmd"])
    assert not any("s3cret" in str(v) for v in seen["env_values"])
    assert "User=other" in seen["cmd"] and seen["cmd"][-1] == "192.168.2.1"
    assert seen["executable"]
    assert seen["wrapper_text"].startswith("#!/bin/sh\n")
    assert "s3cret" not in seen["wrapper_text"]
    assert seen["helper_output"] == b"s3cret pw\n"
    assert setup.install_key("-oProxy", "192.168.2.1", "x")[0] == SshKeySetup.FAILED


def test_install_key_reports_wrong_password_and_changed_host_key(monkeypatch):
    setup = SshKeySetup()
    monkeypatch.setattr(setup, "ensure_local_key", lambda: "")
    monkeypatch.setattr("app.model.ssh_key_setup.shutil.which", lambda name: "/usr/bin/ssh-copy-id")

    def failing(stderr):
        def fake_run(cmd, **kwargs):
            pass  # the FIFO is read by the helper only

            class Result:
                returncode = 1
            Result.stderr = stderr
            return Result()
        return fake_run

    monkeypatch.setattr("app.model.ssh_key_setup.subprocess.run", failing("Permission denied (publickey,password)."))
    assert setup.install_key("martin", "192.168.2.1", "wrong")[0] == SshKeySetup.WRONG_PASSWORD
    monkeypatch.setattr("app.model.ssh_key_setup.subprocess.run", failing("Host key verification failed."))
    result, message = setup.install_key("martin", "192.168.2.1", "pw")
    assert result == SshKeySetup.HOST_KEY_CHANGED and "ssh-keygen -R 192.168.2.1" in message


class FakeDiscovery(LanDiscovery):
    def __init__(self):
        super().__init__(user="other")
        self.reprobed: list[str] = []

    def reprobe(self, addr: str) -> DiscoveredHost:
        self.reprobed.append(addr)
        return _host(addr, "name=router\nsudo=yes\nrsync=yes\n")


def _walk(control):
    yield control
    for child in getattr(control, "controls", None) or []:
        yield from _walk(child)
    content = getattr(control, "content", None)
    if isinstance(content, ft.Control):
        yield from _walk(content)


def test_dialog_clears_password_and_row_updates_after_setup():
    theme.set_mode(theme.DARK)
    discovery = FakeDiscovery()
    panel = DiscoveryPanel(discovery, configured_addrs=lambda: set(), on_add_host=lambda addr: None)
    panel._hosts = [_host("192.168.2.1"), _host("192.168.2.2", changed=True)]
    panel._scanned = True
    panel.refresh_configured()
    rows = [c for c in _walk(panel) if isinstance(c, DescribedSettingRow) and c.get_control().label == "Host"]
    buttons = [[(b.content if isinstance(b.content, str) else b.content.value) for b in r.controls[1:-1] if isinstance(b, ft.OutlinedButton)] for r in rows]
    assert buttons == [["Set up SSH key"], []]
    assert "ssh host key changed" in rows[1].controls[-1].value.lower()

    finished = []

    async def on_finished(result, message):
        finished.append(result)
        await panel._key_setup_finished("192.168.2.1", result, message)

    dialog = SshKeySetupDialog(SshKeySetup(), "other", "192.168.2.1", on_finished)
    dialog._password_field.value = "typed"
    monkey_result = (SshKeySetup.OK, "The ssh key is installed on 192.168.2.1.")
    dialog._setup.install_key = lambda user, addr, password: monkey_result
    asyncio.run(dialog._install_clicked())
    assert dialog._password_field.value == ""
    assert finished == [SshKeySetup.OK]
    assert discovery.reprobed == ["192.168.2.1"]
    rows = [c for c in _walk(panel) if isinstance(c, DescribedSettingRow) and c.get_control().label == "Host"]
    buttons = [[(b.content if isinstance(b.content, str) else b.content.value) for b in r.controls[1:-1] if isinstance(b, ft.OutlinedButton)] for r in rows]
    assert buttons[0] == ["Add host"]
    assert "works now" in panel._message

    # wrong password: dialog keeps its failure, row unchanged
    asyncio.run(panel._key_setup_finished("192.168.2.1", SshKeySetup.WRONG_PASSWORD, "wrong"))
    assert discovery.reprobed == ["192.168.2.1"]


def test_askpass_program_is_executable_and_removed_afterwards(monkeypatch):
    setup = SshKeySetup()
    monkeypatch.setattr(setup, "ensure_local_key", lambda: "")
    monkeypatch.setattr("app.model.ssh_key_setup.shutil.which", lambda name: "/usr/bin/ssh-copy-id")
    seen = {}

    def fake_run(cmd, **kwargs):
        path = Path(kwargs["env"]["SSH_ASKPASS"])
        seen["path"] = path
        seen["is_file"] = path.is_file()
        seen["executable"] = os.access(path, os.X_OK)
        seen["mode"] = path.stat().st_mode & 0o777
        pass  # the FIFO is read by the helper only

        class Result:
            returncode = 0
            stderr = ""
        return Result()

    monkeypatch.setattr("app.model.ssh_key_setup.subprocess.run", fake_run)
    assert setup.install_key("martin", "192.168.2.1", "pw")[0] == SshKeySetup.OK
    assert seen["is_file"] and seen["executable"]
    assert seen["mode"] == 0o700
    assert not seen["path"].exists() and not seen["path"].parent.exists()


def test_fifo_and_wrapper_removed_and_helper_failure_reported(monkeypatch):
    setup = SshKeySetup()
    monkeypatch.setattr(setup, "ensure_local_key", lambda: "")
    monkeypatch.setattr("app.model.ssh_key_setup.shutil.which", lambda name: "/usr/bin/ssh-copy-id")
    seen = {}

    def fake_run(cmd, **kwargs):
        fifo = Path(kwargs["env"][SshKeySetup.ASKPASS_FIFO_ENV])
        seen["fifo"] = fifo

        class Result:
            returncode = 255
            stderr = "rueckgrat-askpass: [Errno 2] No such file or directory\nPermission denied (publickey,password).\n"
        return Result()

    monkeypatch.setattr("app.model.ssh_key_setup.subprocess.run", fake_run)
    result, message = setup.install_key("martin", "192.168.2.1", "pw")
    assert result == SshKeySetup.FAILED
    assert message.startswith("The password could not be passed to ssh")
    assert "pw" not in message.replace("password", "")
    assert not seen["fifo"].exists() and not seen["fifo"].parent.exists()


def test_helper_failure_is_reported_not_wrong_password():
    helper = Path(__file__).resolve().parents[1] / "app" / "model" / "ssh_key_setup.py"
    env = dict(os.environ)
    env.pop("RUECKGRAT_ASKPASS_FIFO", None)
    out = subprocess.run([sys.executable, str(helper)], env=env, capture_output=True)
    assert out.returncode != 0
    assert out.stdout == b""
    assert b"rueckgrat-askpass:" in out.stderr
