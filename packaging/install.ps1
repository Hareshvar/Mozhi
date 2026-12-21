<#
.SYNOPSIS
  Installs Mozhi for the current Windows user (no admin rights needed).

.DESCRIPTION
  Mozhi runs on the official, signed Python from python.org, so it works with
  Windows Smart App Control on (an unsigned setup.exe would be blocked).

  What it does:
    1. Checks Windows (10 version 2004 or later, 64-bit).
    2. Downloads Python 3.12 (embeddable, from python.org), checks its SHA-256
       and its Python Software Foundation signature.
    3. Installs Mozhi's packages from PyPI, each checked against a pinned SHA-256.
    4. Copies Mozhi to %LOCALAPPDATA%\Programs\Mozhi.
    5. Installs the WebView2 runtime if it's missing (Windows 11 has it).
    6. Adds Start menu and desktop shortcuts and an entry in Installed apps.

  Your settings, glossary and calls stay in %APPDATA%\Mozhi and are kept on
  upgrade. Run this script again to upgrade or repair.

.EXAMPLE
  Right-click install.ps1 > Run with PowerShell
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install.ps1 -NoDesktopShortcut
#>
[CmdletBinding()]
param(
    [string]$Source = "",
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA "Programs\Mozhi"),
    [switch]$NoDesktopShortcut,
    [switch]$NoLaunch,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
if (-not $Source) { $Source = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path } }
$ProgressPreference = "SilentlyContinue"  # Invoke-WebRequest is very slow with the progress bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# ---- pinned downloads (tools/build_release.py fills the release lines) ----
$Version = "0.1.0"
$PythonVersion = "3.12.10"
$PythonUrl = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
$PythonSha256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
$PipUrl = "https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl"
$PipSha256 = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
$ReleaseZipUrl = ""     # set in the stand-alone install.ps1 of a release
$ReleaseZipSha256 = ""
$WebView2Url = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
$WebView2Id = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Mozhi"

function Write-Step([string]$text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }
function Write-Ok([string]$text) { Write-Host "    $text" -ForegroundColor Green }
function Write-Note([string]$text) { Write-Host "    $text" -ForegroundColor Yellow }

function Get-Verified([string]$url, [string]$sha256, [string]$path) {
    Invoke-WebRequest -Uri $url -OutFile $path -UseBasicParsing
    $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLower()
    if ($got -ne $sha256.ToLower()) {
        Remove-Item -LiteralPath $path -Force
        throw "Download check failed for $url (SHA-256 $got, expected $sha256). Nothing was installed from it."
    }
}

function Assert-Signed([string]$path, [string]$publisher) {
    $sig = Get-AuthenticodeSignature -LiteralPath $path
    if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notlike "*$publisher*") {
        throw "$path is not signed by $publisher ($($sig.Status))."
    }
}

function Test-WebView2 {
    foreach ($root in "HKLM:\SOFTWARE\WOW6432Node", "HKLM:\SOFTWARE", "HKCU:\Software") {
        $key = "$root\Microsoft\EdgeUpdate\Clients\$WebView2Id"
        $pv = (Get-ItemProperty -Path $key -Name pv -ErrorAction SilentlyContinue).pv
        if ($pv -and $pv -ne "0.0.0.0") { return $pv }
    }
    return $null
}

$temp = Join-Path ([IO.Path]::GetTempPath()) ("mozhi-install-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $temp | Out-Null

try {
    Write-Host "Mozhi $Version installer" -ForegroundColor White

    # 1. Windows
    Write-Step "Checking Windows"
    $build = [Environment]::OSVersion.Version.Build
    if ($build -lt 19041) { throw "Mozhi needs Windows 10 version 2004 (build 19041) or later. This PC has build $build." }
    if (-not [Environment]::Is64BitOperatingSystem) { throw "Mozhi needs 64-bit Windows." }
    Write-Ok "Windows build $build, 64-bit"

    # Mozhi's files: next to this script, or the release zip
    if (-not (Test-Path (Join-Path $Source "mozhi\app.py"))) {
        if (-not $ReleaseZipUrl) { throw "Mozhi's files weren't found next to this script ($Source). Extract the whole Mozhi zip and run install.ps1 from it." }
        Write-Step "Downloading Mozhi $Version"
        $zip = Join-Path $temp "mozhi.zip"
        Get-Verified $ReleaseZipUrl $ReleaseZipSha256 $zip
        Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $temp "src")
        $Source = (Get-ChildItem (Join-Path $temp "src") -Directory | Select-Object -First 1).FullName
        Write-Ok "Downloaded and checked"
    }

    # Close a running Mozhi from this folder (upgrade)
    $running = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) }
    if ($running) {
        Write-Step "Closing Mozhi"
        $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
        Start-Sleep -Seconds 1
    }

    # 2. Python
    $py = Join-Path $InstallDir "python"
    $marker = Join-Path $py "mozhi-python-version.txt"
    if (-not (Test-Path $marker) -or (Get-Content $marker -Raw).Trim() -ne $PythonVersion) {
        Write-Step "Downloading Python $PythonVersion from python.org"
        $pyZip = Join-Path $temp "python.zip"
        Get-Verified $PythonUrl $PythonSha256 $pyZip
        if (Test-Path $py) { Remove-Item -LiteralPath $py -Recurse -Force }
        Expand-Archive -LiteralPath $pyZip -DestinationPath $py
        foreach ($f in "python.exe", "pythonw.exe", "python312.dll") { Assert-Signed (Join-Path $py $f) "Python Software Foundation" }
        Set-Content -LiteralPath $marker -Value $PythonVersion -Encoding ascii
        Write-Ok "Python checked: SHA-256 and Python Software Foundation signature"
    } else {
        Write-Ok "Python $PythonVersion already installed"
    }
    # Where Python looks for modules: its own files, the packages, and Mozhi (no PYTHONPATH, no user site).
    Set-Content -LiteralPath (Join-Path $py "python312._pth") -Encoding ascii -Value @(
        "python312.zip", ".", "Lib\site-packages", "..\app", "import site"
    )
    $python = Join-Path $py "python.exe"

    # 3. Packages
    Write-Step "Installing Mozhi's packages (about 70 MB, checked against pinned hashes)"
    if (-not (Test-Path (Join-Path $py "Lib\site-packages\pip"))) {
        $pipWheel = Join-Path $temp ([IO.Path]::GetFileName($PipUrl))
        Get-Verified $PipUrl $PipSha256 $pipWheel
        # A wheel is a zip: unpacked into site-packages, pip is installed (it won't install itself).
        $pipZip = [IO.Path]::ChangeExtension($pipWheel, ".zip")
        Move-Item -LiteralPath $pipWheel -Destination $pipZip
        Expand-Archive -LiteralPath $pipZip -DestinationPath (Join-Path $py "Lib\site-packages") -Force
        & $python -m pip --version | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Installing pip failed." }
    }
    & $python -m pip install --quiet --require-hashes --only-binary ":all:" --no-cache-dir `
        --no-warn-script-location --disable-pip-version-check `
        --find-links (Join-Path $Source "vendor") -r (Join-Path $Source "requirements-lock.txt")
    if ($LASTEXITCODE -ne 0) { throw "Installing Mozhi's packages failed (see the messages above). Check the internet connection and run the installer again." }
    Write-Ok "Packages installed"

    # 4. Mozhi itself
    Write-Step "Copying Mozhi to $InstallDir"
    $app = Join-Path $InstallDir "app"
    if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
    New-Item -ItemType Directory -Path $app | Out-Null
    Copy-Item -LiteralPath (Join-Path $Source "mozhi") -Destination $app -Recurse
    Get-ChildItem -LiteralPath $app -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $Source "mozhi.ico") -Destination $InstallDir -Force
    Copy-Item -LiteralPath (Join-Path $Source "uninstall.ps1") -Destination $InstallDir -Force
    & $python -m compileall -q $app | Out-Null
    $check = & $python -c "import mozhi, webview, onnxruntime, numpy, sounddevice, soxr, comtypes, pycaw; print(mozhi.__version__)"
    if ($LASTEXITCODE -ne 0 -or $check -ne $Version) { throw "Mozhi was copied but doesn't start (got '$check')." }
    Write-Ok "Mozhi $check is ready"

    # 5. WebView2 (the window Mozhi draws its screens in)
    Write-Step "Checking the WebView2 runtime"
    $wv = Test-WebView2
    if ($wv) {
        Write-Ok "WebView2 $wv"
    } else {
        Write-Note "Not found; installing it from Microsoft"
        $wvSetup = Join-Path $temp "MicrosoftEdgeWebview2Setup.exe"
        Invoke-WebRequest -Uri $WebView2Url -OutFile $wvSetup -UseBasicParsing
        Assert-Signed $wvSetup "Microsoft Corporation"
        Start-Process -FilePath $wvSetup -ArgumentList "/silent", "/install" -Wait
        if (-not (Test-WebView2)) { throw "WebView2 didn't install. Install it from https://developer.microsoft.com/microsoft-edge/webview2 and run this installer again." }
        Write-Ok "WebView2 installed"
    }

    # 6. Shortcuts and the Installed apps entry
    Write-Step "Adding shortcuts"
    $shell = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath("Programs"))
    if (-not $NoDesktopShortcut) { $places += [Environment]::GetFolderPath("Desktop") }
    foreach ($dir in $places) {
        $lnk = $shell.CreateShortcut((Join-Path $dir "Mozhi.lnk"))
        $lnk.TargetPath = Join-Path $py "pythonw.exe"
        $lnk.Arguments = "-m mozhi"
        $lnk.WorkingDirectory = $InstallDir
        $lnk.IconLocation = "$(Join-Path $InstallDir 'mozhi.ico'),0"
        $lnk.Description = "Mozhi: live voice translation for calls"
        $lnk.Save()
    }
    $size = [int]((Get-ChildItem -LiteralPath $InstallDir -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
    $uninstallCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'uninstall.ps1')`""
    New-Item -Path $UninstallKey -Force | Out-Null
    $entry = @{
        DisplayName = "Mozhi"; DisplayVersion = $Version; Publisher = "Mozhi"
        DisplayIcon = (Join-Path $InstallDir "mozhi.ico"); InstallLocation = $InstallDir
        UninstallString = $uninstallCmd; QuietUninstallString = "$uninstallCmd -Quiet"
        URLInfoAbout = "https://github.com/Hareshvar/Mozhi"
    }
    foreach ($k in $entry.Keys) { Set-ItemProperty -Path $UninstallKey -Name $k -Value $entry[$k] }
    foreach ($k in "NoModify", "NoRepair") { Set-ItemProperty -Path $UninstallKey -Name $k -Value 1 -Type DWord }
    Set-ItemProperty -Path $UninstallKey -Name EstimatedSize -Value $size -Type DWord
    Write-Ok "Start menu$(if (-not $NoDesktopShortcut) { ' and desktop' }); Settings > Apps lists Mozhi"

    # VB-CABLE is not bundled (the setup guide links to VB-Audio)
    $cable = Get-CimInstance Win32_SoundDevice | Where-Object { $_.Name -like "*VB-Audio*" }
    Write-Host ""
    Write-Host "Mozhi $Version is installed." -ForegroundColor Green
    if (-not $cable) { Write-Note "VB-CABLE isn't installed yet. Mozhi's setup guide will walk you through it." }

    if (-not $NoLaunch) { Start-Process -FilePath (Join-Path $py "pythonw.exe") -ArgumentList "-m", "mozhi" -WorkingDirectory $InstallDir }
}
catch {
    Write-Host ""
    Write-Host "Mozhi could not be installed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
finally {
    Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    if (-not $NoPause -and [Environment]::UserInteractive) { Write-Host ""; Read-Host "Press Enter to close" | Out-Null }
}
