"""#285 the apps' self-update: GitHubRelease finds the release of the hub's version, UpdateManifest reads its update
entry, ClientUpdate takes a newer build to the platform's installer (download, sha256, size), LinuxInstaller and
WindowsInstaller know their install"""
import asyncio
import hashlib
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from rueckgrat_client.utils import github_release
from rueckgrat_client.utils.github_release import GitHubRelease
from rueckgrat_client.utils.hub import Hub
from rueckgrat_client.utils.update_manifest import UpdateManifest
from rueckgrat_client.utils.client_update import ClientUpdate
from rueckgrat_client.utils.linux_installer import LinuxInstaller
from rueckgrat_client.utils.windows_installer import WindowsInstaller


def entry_text(code=12, data=b"new build", file="rueckgrat-chat-x.apk", platform="android", kind="apk") -> str:
    return json.dumps({"chat": {platform: {"version": "2.0.0", "code": code, "files": {
        kind: {"file": file, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}}}}})


class Response:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.text = body.decode()

    def json(self):
        return json.loads(self._body)

    def iter_content(self, size):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GitHub:
    """api.github.com and its downloads, faked: releases {tag: {asset name: content}}"""
    def __init__(self):
        self.releases: dict[str, dict[str, bytes]] = {}
        self.asked: list[str] = []          # the tags asked for
        self.downloads: list[str] = []
        self.refuse = None                  # a Response the api answers with instead
        self.unreachable = False

    def get(self, url, **kwargs):
        if self.unreachable:
            raise requests.ConnectionError("no network")
        if url.startswith(GitHubRelease.API):
            tag = url[len(GitHubRelease.API):]
            self.asked.append(tag)
            if self.refuse is not None:
                return self.refuse
            if tag not in self.releases:
                return Response(404, b'{"message": "Not Found"}')
            assets = [{"name": name, "browser_download_url": f"https://github.com/dl/{tag}/{name}"} for name in self.releases[tag]]
            return Response(200, json.dumps({"tag_name": tag, "assets": assets}).encode())
        tag, name = url.removeprefix("https://github.com/dl/").split("/")
        self.downloads.append(name)
        return Response(200, self.releases[tag][name])


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()
    monkeypatch.setattr(github_release.requests, "get", fake.get)
    return fake


# ---------------------------------------------------------------- UpdateManifest, GitHubRelease
def test_an_update_entry_is_read_for_its_app_and_platform():
    entry = UpdateManifest(entry_text())
    assert entry.build("chat", "android")["code"] == 12
    assert entry.build("chat", "windows") is None and entry.build("surveillance", "android") is None
    assert UpdateManifest(None).build("chat", "android") is None and UpdateManifest("not json").build("chat", "android") is None


def test_a_file_entry_that_could_leave_the_cache_folder_is_not_a_build():
    assert UpdateManifest(entry_text(file="../evil.apk")).build("chat", "android") is None


def test_the_release_is_found_by_its_tag_with_or_without_v(github, tmp_path):
    github.releases["0.45.0"] = {"a.json": b"{}"}
    release = GitHubRelease()
    assert release.find("0.45.0") and github.asked == ["v0.45.0", "0.45.0"]
    assert release.text("a.json") == "{}" and release.text("b.json") is None
    github.releases["v0.46.0"] = {"b.apk": b"apk"}
    assert release.find("v0.46.0") and github.asked[-1] == "v0.46.0"
    assert release.download("b.apk", tmp_path / "b.apk") and (tmp_path / "b.apk").read_bytes() == b"apk"
    assert not release.find("0.47.0") and release.text("b.apk") is None     # no release: nothing


def test_unreachable_github_is_quietly_nothing(github):
    github.unreachable = True
    assert not GitHubRelease().find("0.45.0")


def test_the_rate_limit_is_waited_out(github, monkeypatch):
    github.releases["v0.45.0"] = {}
    github.refuse = Response(403, b"{}", {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "2000"})
    monkeypatch.setattr(github_release.time, "time", lambda: 1000.0)
    release = GitHubRelease()
    assert not release.find("0.45.0") and len(github.asked) == 1
    github.refuse = None
    assert not release.find("0.45.0") and len(github.asked) == 1     # not asked before the reset
    monkeypatch.setattr(github_release.time, "time", lambda: 2001.0)
    assert release.find("0.45.0")


# ---------------------------------------------------------------- ClientUpdate
class Installer:
    def __init__(self, kind="apk", takes=True):
        self._kind, self.takes, self.installed = kind, takes, []

    def kind(self):
        return self._kind

    async def install(self, path):
        self.installed.append(Path(path).read_bytes())
        return self.takes


@pytest.fixture
def setup(github, tmp_path, monkeypatch):
    """an app of build 10, a hub of version 2.0.0 and its release on GitHub, faked"""
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "build.json").write_text('{"version": "1.0.0", "code": 10, "hash": "abc"}')
    monkeypatch.setattr(Hub, "_hub_version", "2.0.0")
    monkeypatch.setattr(ClientUpdate, "_source_checkout", staticmethod(lambda: False))
    monkeypatch.setattr(ClientUpdate, "platform", staticmethod(lambda: "android"))

    def publish(served=b"new build", tag="v2.0.0", **kwargs):
        github.releases[tag] = {"rueckgrat-chat-update-android.json": entry_text(**kwargs).encode(),
                                kwargs.get("file", "rueckgrat-chat-x.apk"): served}

    def update(installer, auto_update=True):
        return ClientUpdate("chat", SimpleNamespace(auto_update=auto_update), installer, assets, tmp_path / "cache")

    return SimpleNamespace(github=github, publish=publish, update=update, cache=tmp_path / "cache" / "update", assets=assets)


def test_a_newer_build_is_downloaded_checked_and_installed_once(setup):
    setup.publish(code=12)
    installer = Installer()
    update = setup.update(installer)
    assert update.code() == 10 and update.enabled()
    asyncio.run(update.check())
    assert installer.installed == [b"new build"]
    assert (setup.cache / "rueckgrat-chat-x.apk").is_file()
    asyncio.run(update.check(urgent=True))      # taken: not again this run
    assert len(installer.installed) == 1


def test_github_is_asked_again_only_after_hours_a_new_hub_version_or_when_urgent(setup, monkeypatch):
    update = setup.update(Installer())
    asyncio.run(update.check())
    asked = len(setup.github.asked)
    assert asked == 2               # no release yet: v2.0.0 and 2.0.0
    asyncio.run(update.check())     # the next heartbeat
    assert len(setup.github.asked) == asked
    asyncio.run(update.check(urgent=True))      # the hub blocks this app
    assert len(setup.github.asked) == 2 * asked
    monkeypatch.setattr(Hub, "_hub_version", "2.1.0")
    asyncio.run(update.check())
    assert setup.github.asked[-2:] == ["v2.1.0", "2.1.0"]
    monkeypatch.setattr(Hub, "_hub_version", "unknown")     # an older hub: no release to look for
    asyncio.run(update.check(urgent=True))
    assert setup.github.asked[-1] == "2.1.0"


def test_an_installer_that_can_not_take_it_yet_gets_it_again_without_a_new_download(setup):
    setup.publish(code=12)
    installer = Installer(takes=False)      # e.g. the phone does not let the app install yet
    update = setup.update(installer)
    asyncio.run(update.check())
    asyncio.run(update.check(urgent=True))
    assert len(installer.installed) == 2 and setup.github.downloads.count("rueckgrat-chat-x.apk") == 1


def test_a_download_that_does_not_match_its_entry_is_removed_and_not_installed(setup):
    setup.publish(code=12, served=b"tampered")
    installer = Installer()
    asyncio.run(setup.update(installer).check())
    assert installer.installed == [] and not (setup.cache / "rueckgrat-chat-x.apk").exists()


def test_nothing_happens_for_the_same_or_an_older_build_another_kind_or_no_entry(setup):
    for kwargs in ({"code": 10}, {"code": 9}, {"code": 12, "kind": "deb"}):
        setup.publish(**kwargs)
        installer = Installer()
        asyncio.run(setup.update(installer).check())
        assert installer.installed == [], kwargs
    setup.publish(code=12)
    del setup.github.releases["v2.0.0"]["rueckgrat-chat-update-android.json"]
    installer = Installer()
    asyncio.run(setup.update(installer).check())
    assert installer.installed == [] and "rueckgrat-chat-x.apk" not in setup.github.downloads


def test_switched_off_without_build_json_or_installer_it_does_not_update(setup):
    setup.publish(code=12)
    assert not setup.update(Installer(), auto_update=False).enabled()
    assert not setup.update(Installer(kind="")).enabled()       # e.g. the zip on Windows
    assert not setup.update(None).enabled()
    (setup.assets / "build.json").unlink()
    assert not setup.update(Installer()).enabled()


def test_this_source_checkout_never_updates_itself():
    assert ClientUpdate._source_checkout()


# ---------------------------------------------------------------- LinuxInstaller, WindowsInstaller
def bundle(folder: Path, name="chat", content=b"old") -> Path:
    (folder / "lib").mkdir(parents=True)
    (folder / "data").mkdir()
    (folder / name).write_bytes(content)
    return folder / name


def test_linux_knows_its_install(tmp_path):
    assert LinuxInstaller(exe=Path("/usr/bin/python3.13"), appimage="").kind() == ""
    assert LinuxInstaller(exe=bundle(tmp_path / "anywhere" / "rueckgrat-chat"), appimage="").kind() == "tar.gz"
    assert LinuxInstaller(exe=tmp_path / "loose" / "chat", appimage="").kind() == ""
    (tmp_path / "chat.AppImage").write_text("x")
    assert LinuxInstaller(exe=Path("/tmp/.mount_x/chat"), appimage=str(tmp_path / "chat.AppImage")).kind() == "AppImage"


def test_a_package_gets_the_line_for_its_package_manager(monkeypatch):
    installer = LinuxInstaller(exe=Path("/opt/rueckgrat-chat/chat"), appimage="")
    installer._kind = "deb"
    assert installer.command(Path("/home/me/.cache/update/rueckgrat chat.deb")) == "sudo apt install '/home/me/.cache/update/rueckgrat chat.deb'"
    installer._kind = "archlinux"
    assert installer.command(Path("/c/a.pkg.tar.zst")) == "sudo pacman -U /c/a.pkg.tar.zst"
    installer._kind = "rpm"
    monkeypatch.setattr("shutil.which", lambda tool: "/usr/bin/zypper" if tool == "zypper" else None)
    assert installer.command(Path("/c/a.rpm")) == "sudo zypper install /c/a.rpm"
    shown = []
    installer._offer = shown.append
    assert asyncio.run(installer.install(Path("/c/a.rpm"))) and shown == ["sudo zypper install /c/a.rpm"]


def test_the_update_ready_dialog_has_a_copy_button_for_the_command():
    """the line to install the downloaded package can be copied with one click"""
    import flet as ft
    from rueckgrat_client.ui.copy_button import CopyButton
    shown = []
    LinuxInstaller(page=SimpleNamespace(show_dialog=shown.append))._offer("sudo apt install /c/a.deb")
    assert len(shown) == 1 and shown[0].title.value == "Update ready"
    row = next(c for c in shown[0].content.controls if isinstance(c, ft.Row))
    copy = next(c for c in row.controls if isinstance(c, CopyButton))
    assert copy.text() == "sudo apt install /c/a.deb"
    assert any(isinstance(c, ft.Text) and c.value == "sudo apt install /c/a.deb" for c in row.controls)


def test_the_tar_bundle_is_swapped_for_the_new_one_and_started_again(tmp_path, monkeypatch):
    exe = bundle(tmp_path / "apps" / "my-chat")
    new = tmp_path / "new" / "rueckgrat-chat"
    bundle(new, content=b"new")
    archive = tmp_path / "rueckgrat-chat-x.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(new, arcname="rueckgrat-chat")
    restarted = []
    monkeypatch.setattr(LinuxInstaller, "_restart", staticmethod(restarted.append))
    installer = LinuxInstaller(exe=exe, appimage="")
    asyncio.run(installer.install(archive))
    assert exe.read_bytes() == b"new" and restarted == [exe]
    assert [p.name for p in (tmp_path / "apps").iterdir()] == ["my-chat"]      # nothing left beside it


def test_an_archive_without_the_app_leaves_the_bundle_alone(tmp_path, monkeypatch):
    exe = bundle(tmp_path / "apps" / "rueckgrat-chat")
    archive = tmp_path / "x.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("other/readme")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"hi"))
    monkeypatch.setattr(LinuxInstaller, "_restart", staticmethod(lambda exe: pytest.fail("restarted")))
    with pytest.raises(ValueError):
        asyncio.run(LinuxInstaller(exe=exe, appimage="").install(archive))
    assert exe.read_bytes() == b"old"


def test_the_appimage_is_replaced_and_started_again(tmp_path, monkeypatch):
    appimage = tmp_path / "Rueckgrat.AppImage"
    appimage.write_bytes(b"old")
    download = tmp_path / "new.AppImage"
    download.write_bytes(b"new")
    restarted = []
    monkeypatch.setattr(LinuxInstaller, "_restart", staticmethod(restarted.append))
    asyncio.run(LinuxInstaller(exe=Path("/tmp/.mount_x/chat"), appimage=str(appimage)).install(download))
    assert appimage.read_bytes() == b"new" and appimage.stat().st_mode & 0o111 and restarted == [appimage]


def test_windows_updates_only_what_its_setup_installed(tmp_path):
    exe = tmp_path / "Rueckgrat" / "rueckgrat-chat.exe"
    exe.parent.mkdir()
    exe.write_text("x")
    assert WindowsInstaller(exe).kind() == ""                   # the zip
    (exe.parent / "unins000.exe").write_text("x")
    assert WindowsInstaller(exe).kind() == "exe"
    assert WindowsInstaller(tmp_path / "python.exe").kind() == ""
    assert WindowsInstaller.SETUP_ARGS == ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/RELAUNCH=1"]


def test_the_inno_script_relaunches_only_for_the_self_update():
    root = Path(__file__).resolve().parents[3]
    script = (root / "rueckgrat" / "chat" / "windows" / "rueckgrat-chat.iss").read_bytes().decode("utf-8-sig")
    assert "CloseApplications=yes" in script
    assert "Check: Relaunch" in script and "{param:RELAUNCH|0}" in script
    relaunch = next(line for line in script.splitlines() if "Check: Relaunch" in line)
    assert "skipifsilent" not in relaunch



# ---------------------------------------------------------------- Android (chat's AndroidInstaller, the extension)
class ApkService:
    def __init__(self, allowed):
        self.allowed, self.opened, self.installed = allowed, 0, []

    async def can_install(self):
        return self.allowed

    async def open_install_settings(self):
        self.opened += 1
        return True

    async def install(self, path):
        self.installed.append(path)
        return True


def test_the_phone_asks_once_for_the_install_permission_then_installs(monkeypatch):
    import app.utils.android_installer as android
    asked = []

    async def open_box(page, message, title=None, kind="question", ok_text="Ok"):
        asked.append(title)
        return True
    monkeypatch.setattr(android.MessageBox, "open", open_box)
    installer = android.AndroidInstaller(SimpleNamespace(platform=None))
    assert installer.kind() == ""                               # not on a phone: no self-update
    service = ApkService(allowed=False)
    installer._service = service
    assert installer.kind() == "apk"
    assert not asyncio.run(installer.install(Path("/c/a.apk")))
    assert not asyncio.run(installer.install(Path("/c/a.apk")))
    assert asked == ["Update"] and service.opened == 1          # one dialog per run, not every heartbeat
    service.allowed = True
    assert asyncio.run(installer.install(Path("/c/a.apk"))) and service.installed == ["/c/a.apk"]


def test_the_apk_brings_the_installer_extension_and_its_permission():
    import tomllib
    chat = Path(__file__).resolve().parents[1]
    flet = tomllib.loads((chat / "pyproject.toml").read_text())["tool"]["flet"]
    assert "flet-apk-installer" in flet["android"]["dependencies"]
    assert flet["dev_packages"]["flet-apk-installer"] == "extensions/flet_apk_installer"
    assert flet["android"]["permission"]["android.permission.REQUEST_INSTALL_PACKAGES"] is True
    extension = chat / "extensions" / "flet_apk_installer" / "src"
    manifest = (extension / "flutter" / "flet_apk_installer" / "android" / "src" / "main" / "AndroidManifest.xml").read_text()
    assert "REQUEST_INSTALL_PACKAGES" in manifest and "MY_PACKAGE_REPLACED" in manifest
    java = (extension / "flutter" / "flet_apk_installer" / "android" / "src" / "main" / "java" / "com" / "rueckgrat"
            / "flet_apk_installer" / "FletApkInstallerPlugin.java").read_text()
    assert "USER_ACTION_NOT_REQUIRED" in java and "setRequestUpdateOwnership(true)" in java
    for method in ("can_install", "open_install_settings", "install"):
        assert f'"{method}"' in (extension / "flet_apk_installer" / "apk_installer.py").read_text()


class DialogPage:
    """a page that answers the first dialog it gets with the button labelled answer"""

    def __init__(self, answer: str):
        self.answer, self.dialogs = answer, []

    def show_dialog(self, dialog):
        self.dialogs.append(dialog)
        button = next(b for b in dialog.actions if b.content == self.answer)
        asyncio.get_running_loop().call_soon(button.on_click, None)

    def pop_dialog(self):
        pass


def windows_install(monkeypatch, tmp_path, answer: str):
    import rueckgrat_client.utils.windows_installer as windows
    started, exited = [], []
    monkeypatch.setattr(windows.subprocess, "Popen", lambda args, **kw: started.append(args))
    monkeypatch.setattr(windows.os, "_exit", exited.append)
    page = DialogPage(answer)
    taken = asyncio.run(WindowsInstaller(tmp_path / "rueckgrat-chat.exe", page=page).install(tmp_path / "setup.exe"))
    return taken, started, exited, page


def test_windows_asks_before_the_setup_closes_the_window_later_keeps_it_for_the_next_look(monkeypatch, tmp_path):
    """#291 the quiet update closed the window and opened a new one without a word"""
    taken, started, exited, page = windows_install(monkeypatch, tmp_path, "Later")
    assert len(page.dialogs) == 1 and taken is False and started == [] and exited == []


def test_windows_restart_now_runs_the_setup_and_quits(monkeypatch, tmp_path):
    taken, started, exited, page = windows_install(monkeypatch, tmp_path, "Restart now")
    assert started[0][0] == str(tmp_path / "setup.exe") and "/RELAUNCH=1" in started[0] and exited == [0]



def test_windows_and_linux_installers_strip_flet_and_python_env_on_restart(monkeypatch, tmp_path):
    from rueckgrat_client.utils.linux_installer import LinuxInstaller

    dirty = {
        "PATH": "/usr/bin",
        "LOCALAPPDATA": "C:\\Users\\martin\\AppData\\Local",
        "FLET_SERVER_PORT": "54321",
        "FLET_DART_BRIDGE_PORT": "12345",
        "FLET_APP_STORAGE_TEMP": "/tmp/flet",
        "SERIOUS_PYTHON_SITE_PACKAGES": "/tmp/sp",
        "PYTHONPATH": "/tmp/old",
        "PYTHONHOME": "/tmp/py",
    }
    cleaned = WindowsInstaller.clean_env(dirty)
    assert cleaned == {"PATH": "/usr/bin", "LOCALAPPDATA": "C:\\Users\\martin\\AppData\\Local"}

    seen = []
    monkeypatch.setattr("rueckgrat_client.utils.windows_installer.os.environ", dict(dirty))
    monkeypatch.setattr("rueckgrat_client.utils.windows_installer.subprocess.Popen",
                        lambda cmd, **kw: seen.append((cmd, kw)))
    monkeypatch.setattr("rueckgrat_client.utils.windows_installer.os._exit",
                        lambda code: (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit) as exc:
        asyncio.run(WindowsInstaller(tmp_path / "rueckgrat-chat.exe").install(tmp_path / "setup.exe"))
    assert exc.value.code == 0
    assert seen[0][1]["env"] == cleaned

    linux_seen = []
    monkeypatch.setattr("rueckgrat_client.utils.linux_installer.os.environ", {**dirty, "APPIMAGE": "/tmp/app.AppImage"})
    monkeypatch.setattr("rueckgrat_client.utils.linux_installer.subprocess.Popen",
                        lambda cmd, **kw: linux_seen.append((cmd, kw)))
    monkeypatch.setattr("rueckgrat_client.utils.linux_installer.os._exit",
                        lambda code: (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit) as exc:
        LinuxInstaller._restart(tmp_path / "rueckgrat-chat")
    assert exc.value.code == 0
    assert linux_seen[0][1]["env"] == cleaned
