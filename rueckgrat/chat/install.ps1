# Without a switch: the venv and the requirements for run.ps1.
# -Installer: builds the Windows installer (rueckgrat-chat-<version>-x64-setup.exe) and a zip (rueckgrat-chat-<version>-x64.zip)
# in dist\ of the project with scripts\windows_installer.ps1 (shared with the surveillance app), the counterpart of
# install.sh --linux-packages. Needs Visual Studio (Build Tools) with the "Desktop development with C++" workload,
# Inno Setup 6 and git; flet installs Flutter itself.
param([switch]$Installer)

if ($Installer) {
    & "$PSScriptRoot\..\..\scripts\windows_installer.ps1" chat
    return
}

Set-Location $PSScriptRoot

if (-not (Test-Path .venv)) {
    python -m venv .venv
}

# the .ps1 by name: plain "activate" can be the cmd script, which does not change this session
.venv\Scripts\Activate.ps1

pip install -r requirements.txt --upgrade
