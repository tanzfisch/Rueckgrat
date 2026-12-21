"""#258 the Windows installer's files: the dependency list, the Inno Setup script, install.ps1 and the release workflow.
nothing is built or run here (that needs Windows), these only keep the files consistent"""
import re
import tomllib
import uuid
from pathlib import Path

import pytest

CHAT = Path(__file__).resolve().parents[1]
ROOT = CHAT.parents[1]
ANDROID_ONLY = {"flet-foreground-service", "flet-notifications", "flet-audio", "flet-geolocator"}


def _names(dependencies: list[str]) -> set[str]:
    return {re.split(r"[=<>!~\[ ]", dependency, maxsplit=1)[0] for dependency in dependencies}


@pytest.fixture(scope="module")
def flet() -> dict:
    return tomllib.loads((CHAT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["flet"]


def test_windows_depends_on_the_linux_list_without_the_android_extensions(flet):
    windows, linux = _names(flet["windows"]["dependencies"]), _names(flet["linux"]["dependencies"])
    assert windows == linux
    assert not windows & ANDROID_ONLY


def test_the_exe_and_its_properties_are_not_flets_defaults(flet):
    assert flet["windows"]["artifact"] == "rueckgrat-chat"
    assert "Your Company" not in flet["company"] + flet["copyright"]


def test_the_windows_icon_is_the_same_logo_as_the_linux_one():
    assert (CHAT / "assets" / "icon_windows.png").read_bytes() == (CHAT / "assets" / "icon_linux.png").read_bytes()


def test_the_inno_script_installs_per_user_and_updates_in_place():
    raw = (CHAT / "windows" / "rueckgrat-chat.iss").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                      # Inno Setup reads a script without a BOM as ANSI
    script = raw.decode("utf-8-sig").replace("\r\n", "\n")
    # #277 the id is a #define, so the surveillance's script can set its own before it includes this one
    assert uuid.UUID(re.search(r'^\s*#define AppId "\{\{(.+?)\}"\s*$', script, re.M).group(1))
    assert "PrivilegesRequired=lowest" in script
    assert r"DefaultDirName={localappdata}\Programs\{#AppFolder}" in script
    assert '#define AppFolder "Rueckgrat"' in script     # #277 the folder is a #define too, the surveillance sets its own
    assert '#define AppName "Rückgrat"' in script
    assert "#ifndef AppVersion" in script and "{#AppVersion}" in script
    assert "{autoprograms}" in script and "Tasks: desktopicon" in script and "unchecked" in script


def test_install_ps1_keeps_its_default_and_names_the_files_like_the_workflow_uploads_them():
    script = (CHAT / "install.ps1").read_text(encoding="utf-8")
    assert script.isascii()                                     # Windows PowerShell 5.1 reads a file without a BOM as ANSI
    assert "param([switch]$Installer)" in script
    # #277 -Installer runs the shared scripts\windows_installer.ps1, which builds chat and the surveillance
    assert '& "$PSScriptRoot\..\..\scripts\windows_installer.ps1" chat' in script
    build = (ROOT / "scripts" / "windows_installer.ps1").read_text(encoding="utf-8")
    assert build.isascii()
    assert build.index("pip install -r $requirements") < build.index("flet build windows")
    assert '$name = "rueckgrat-$App"' in build and '$file = "$name-$version-x64"' in build
    assert '"/DOutputName=$file-setup"' in build


def test_the_release_workflow_builds_and_uploads_the_windows_files():
    yaml = pytest.importorskip("yaml")
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["windows-installer"]
    assert job["runs-on"] == "windows-2022"
    runs = [step.get("run", "") for step in job["steps"]]
    assert "./scripts/windows_installer.ps1 ${{ matrix.app }}" in runs     # #277 chat and the surveillance
    assert any("gh release upload" in run and "-x64*" in run for run in runs)
    assert {"ref", "upload"} <= set(workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"])


def test_the_inno_script_clears_flet_runtime_env_and_sets_working_dir_on_relaunch():
    script = (CHAT / "windows" / "rueckgrat-chat.iss").read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
    assert 'WorkingDir: "{app}"' in script
    assert "SetEnvironmentVariableW@kernel32.dll stdcall" in script
    for var in ("FLET_SERVER_PORT", "FLET_DART_BRIDGE_PORT", "PYTHONPATH", "PYTHONHOME", "SERIOUS_PYTHON_SITE_PACKAGES"):
        assert f"ClearEnvVar('{var}', 0);" in script
    assert "ClearRuntimeEnv;" in script
