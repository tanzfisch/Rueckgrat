; Inno Setup 6 script of the Windows installer, built by install.ps1 -Installer:
;   ISCC.exe /DAppVersion=0.39.0 /DOutputName=rueckgrat-chat-0.39.0-x64-setup rueckgrat-chat.iss
; the app comes from ..\build\windows (flet build windows), the setup lands in ..\..\..\dist.
; this file is UTF-8 with a BOM, Inno Setup reads it as ANSI otherwise and the name loses its umlaut
#ifndef AppVersion
  #error Pass the version: ISCC.exe /DAppVersion=0.39.0 rueckgrat-chat.iss
#endif
#ifndef OutputName
  #define OutputName "rueckgrat-chat-" + AppVersion + "-x64-setup"
#endif
#define AppName "Rückgrat"
#define AppExe "rueckgrat-chat.exe"
; the exe's icon (the logo) is made by flet, from assets\icon_windows.png
#define AppIcon "..\build\flutter\windows\runner\resources\app_icon.ico"

[Setup]
; never change this GUID: a setup with the same AppId updates the installed version in place
AppId={{7D3D9B20-C888-48E1-969C-8F0E49EC75C1}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Martin A. Loga
AppPublisherURL=https://github.com/tanzfisch/Rueckgrat
; per user, no admin rights
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Rueckgrat
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\..\..\dist
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
#if FileExists(SourcePath + AppIcon)
SetupIconFile={#AppIcon}
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\build\windows\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
