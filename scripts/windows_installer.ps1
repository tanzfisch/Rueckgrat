# #277 builds the Windows installer (rueckgrat-<app>-<version>-x64-setup.exe) and a zip (rueckgrat-<app>-<version>-x64.zip) of the
# chat or the surveillance app in dist\ of the project, the counterpart of install.sh --linux-packages [chat|surveillance].
# Needs Visual Studio (Build Tools) with the "Desktop development with C++" workload, Inno Setup 6 and git; flet installs
# Flutter itself. chat\install.ps1 -Installer runs it for the chat:
#   scripts\windows_installer.ps1 surveillance
param([ValidateSet("chat", "surveillance")][string]$App = "chat")

$root = (Resolve-Path "$PSScriptRoot\..").Path
$appDir = "$root\rueckgrat\$App"
$assets = "$appDir\assets"
$dist = "$root\dist"
$name = "rueckgrat-$App"
Set-Location $appDir

if (-not (Test-Path .venv)) {
    python -m venv .venv
}
# the .ps1 by name: plain "activate" can be the cmd script, which does not change this session
.venv\Scripts\Activate.ps1

# the installer is made by Inno Setup: look for it before the long build
$iscc = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
if (-not $iscc) {
    $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $iscc) {
    throw "Inno Setup 6 not found, install it with: winget install JRSoftware.InnoSetup"
}

# the files are named after the release tag, or the commit when HEAD is not a release (dist_suffix in install.sh)
$version = git -C $root describe --tags --exact-match HEAD 2>$null
if (-not $version) { $version = git -C $root rev-parse --short HEAD 2>$null }
if (-not $version) { $version = "unknown" }

# same as prepare_flet_build in install.sh: the app trusts the hub through the caddy cert bundled in assets, the
# Credits and Licenses settings pages and the version read these, the build has no project root
New-Item -ItemType Directory -Force $assets | Out-Null
$cert = "$root\rueckgrat\caddy\rueckgrat-caddy.cert"
if (Test-Path $cert) {
    Copy-Item $cert $assets -Force
} elseif (Test-Path "$assets\rueckgrat-caddy.cert") {
    Write-Warning "$cert not found, using the older copy in assets\ (it may not match the hub)"
} else {
    Write-Warning "no caddy certificate yet ($cert is missing), the app asks to trust the hub on its first use"
}
Copy-Item "$root\CREDITS.md", "$root\THIRD_PARTY_LICENSES.md", "$root\changelog.md" $assets -Force

# chat's requirements_desktop.txt and the surveillance's requirements.txt bring the flet CLI
$requirements = if (Test-Path requirements_desktop.txt) { "requirements_desktop.txt" } else { "requirements.txt" }
pip install -r $requirements
if ($LASTEXITCODE) { throw "could not install the flet build tools" }

# the product name (window title, exe properties) has an umlaut: written as a character code, Windows PowerShell 5.1
# reads a script without BOM as ANSI
$product = "R$([char]0xFC)ckgrat"
if ($App -eq "surveillance") { $product += " Surveillance" }

# the surveillance shares files with chat by symlinks. git on Windows checks them out either as small files holding
# the link's target (core.symlinks off) or as real symlinks (e.g. GitHub Actions), and serious_python fails to copy
# Windows symlinks into its temp dir. Replace both kinds with real copies for the build, then restore them via git
$links = @()
git -C $root ls-files -s -- "rueckgrat/$App" | Where-Object { $_ -like "120000 *" } | ForEach-Object {
    $meta, $rel = $_ -split "`t", 2
    $sha = ($meta -split " ")[1]
    $path = Join-Path $root $rel
    $item = Get-Item $path -Force -ErrorAction SilentlyContinue
    if ($item) {
        $target = (git -C $root cat-file blob $sha).Trim()
        $links += @{ Path = $path; Rel = $rel; Target = $target; IsDir = $item.PSIsContainer; IsLink = [bool]$item.LinkType }
    }
}

# flet prints emoji; the CI console (cp1252) cannot encode them, so Python writes UTF-8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$replaced = @()
try {
    foreach ($link in $links) {
        $source = [IO.Path]::GetFullPath((Join-Path (Split-Path $link.Path) $link.Target))
        if ($link.IsLink -and $link.IsDir) {
            [IO.Directory]::Delete($link.Path)
        } elseif ($link.IsLink) {
            [IO.File]::Delete($link.Path)
        } else {
            Remove-Item $link.Path -Force
        }
        $replaced += $link
        Copy-Item $source $link.Path -Recurse -ErrorAction Stop
    }
    flet clean
    flet build windows --yes --product $product
    if ($LASTEXITCODE) { throw "flet build windows failed" }
} finally {
    foreach ($link in $replaced) {
        Remove-Item $link.Path -Recurse -Force -ErrorAction SilentlyContinue
        git -C $root checkout -- $link.Rel
    }
}
if (-not (Test-Path "build\windows\$name.exe")) { throw "build finished but build\windows\$name.exe is missing" }

New-Item -ItemType Directory -Force $dist | Out-Null
$file = "$name-$version-x64"

# the zip holds one folder, so it unpacks into a folder of its own
$stage = "$appDir\build\zip\$name"
Remove-Item "$appDir\build\zip" -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force "$appDir\build\zip" | Out-Null
Copy-Item build\windows $stage -Recurse
Compress-Archive -Path $stage -DestinationPath "$dist\$file.zip" -Force
Write-Host "zip: $dist\$file.zip"

& $iscc "/DAppVersion=$version" "/DOutputName=$file-setup" "windows\$name.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Write-Host "installer: $dist\$file-setup.exe"
