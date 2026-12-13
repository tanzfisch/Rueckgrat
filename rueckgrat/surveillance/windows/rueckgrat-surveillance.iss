; Inno Setup 6 script of the surveillance app's Windows installer, built by scripts\windows_installer.ps1 surveillance:
;   ISCC.exe /DAppVersion=0.44.0 /DOutputName=rueckgrat-surveillance-0.44.0-x64-setup rueckgrat-surveillance.iss
; chat's script with the surveillance's name, exe, AppId and folder; its paths are relative to this file, so the app
; comes from ..\build\windows of the surveillance. UTF-8 with a BOM like chat's, for the umlaut
#define App "rueckgrat-surveillance"
#define AppName "Rückgrat Surveillance"
; never change this GUID: a setup with the same AppId updates the installed version in place
#define AppId "{{0D469B43-A0B2-4DCA-97ED-4C0645042FCB}"
#define AppFolder "RueckgratSurveillance"
#include "..\..\chat\windows\rueckgrat-chat.iss"
