; Inno Setup 6 script of the Windows installer, built by install.ps1 -Installer (scripts\windows_installer.ps1):
;   ISCC.exe /DAppVersion=0.39.0 /DOutputName=rueckgrat-chat-0.39.0-x64-setup rueckgrat-chat.iss
; the app comes from ..\build\windows (flet build windows), the setup lands in ..\..\..\dist.
; this file is UTF-8 with a BOM, Inno Setup reads it as ANSI otherwise and the name loses its umlaut.
; the surveillance's script (#277) sets App, AppName, AppId and AppFolder and includes this one
#ifndef AppVersion
  #error Pass the version: ISCC.exe /DAppVersion=0.39.0 rueckgrat-chat.iss
#endif
#ifndef App
  #define App "rueckgrat-chat"
#endif
#ifndef AppName
  #define AppName "Rückgrat"
#endif
; never change chat's GUID: a setup with the same AppId updates the installed version in place
#ifndef AppId
  #define AppId "{{7D3D9B20-C888-48E1-969C-8F0E49EC75C1}"
#endif
#ifndef AppFolder
  #define AppFolder "Rueckgrat"
#endif
#ifndef OutputName
  #define OutputName App + "-" + AppVersion + "-x64-setup"
#endif
#define AppExe App + ".exe"
; the exe's icon (the logo) is made by flet, from assets\icon_windows.png
#define AppIcon "..\build\flutter\windows\runner\resources\app_icon.ico"

[Setup]
AppId={#AppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Martin A. Loga
AppPublisherURL=https://github.com/tanzfisch/Rueckgrat
; per user, no admin rights
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppFolder}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\..\..\dist
OutputBaseFilename={#OutputName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
; #285 the app's self-update runs a new setup while the app is still closing: setup closes it (the app starts again by [Run])
CloseApplications=yes
RestartApplications=no
#if FileExists(SourcePath + AppIcon)
SetupIconFile={#AppIcon}
#endif

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\build\windows\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; #285 the app's self-update (WindowsInstaller) runs the setup with /VERYSILENT /RELAUNCH=1: the app starts again after it
Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Flags: nowait; Check: Relaunch

[Code]
function ClearEnvVar(lpName: String; lpValue: LongInt): BOOL;
  external 'SetEnvironmentVariableW@kernel32.dll stdcall';

// #322 drop Flet / embedded Python runtime variables inherited from an older app before [Run] starts the new one
procedure ClearRuntimeEnv;
begin
  ClearEnvVar('FLET_SERVER_PORT', 0);
  ClearEnvVar('FLET_SERVER_IP', 0);
  ClearEnvVar('FLET_DART_BRIDGE_PORT', 0);
  ClearEnvVar('FLET_SERVER_UDS_PATH', 0);
  ClearEnvVar('FLET_PLATFORM', 0);
  ClearEnvVar('FLET_ASSETS_DIR', 0);
  ClearEnvVar('FLET_APP_CONSOLE', 0);
  ClearEnvVar('FLET_APP_STORAGE_DATA', 0);
  ClearEnvVar('FLET_APP_STORAGE_TEMP', 0);
  ClearEnvVar('FLET_APP_STORAGE_CACHE', 0);
  ClearEnvVar('FLET_SECRET_KEY', 0);
  ClearEnvVar('FLET_WEB_APP_PATH', 0);
  ClearEnvVar('FLET_DISPLAY_URL_PREFIX', 0);
  ClearEnvVar('FLET_FORCE_WEB_SERVER', 0);
  ClearEnvVar('FLET_LOG_LEVEL', 0);
  ClearEnvVar('FLET_VIEW_PATH', 0);
  ClearEnvVar('PYTHONPATH', 0);
  ClearEnvVar('PYTHONHOME', 0);
  ClearEnvVar('PYTHONEXECUTABLE', 0);
  ClearEnvVar('PYTHONNOUSERSITE', 0);
  ClearEnvVar('SERIOUS_PYTHON_SITE_PACKAGES', 0);
end;

// #285 /RELAUNCH=1 on the setup's command line
function Relaunch: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
  if Result then
    ClearRuntimeEnv;
end;
