<#
.SYNOPSIS
  Removes Mozhi (Settings > Apps > Mozhi > Uninstall runs this).

.DESCRIPTION
  Removes the program folder, the shortcuts and the Installed apps entry.
  Your settings, glossary, call transcripts and summaries in %APPDATA%\Mozhi are
  kept unless you choose to delete them (or pass -RemoveData). The Sarvam key
  is in the same folder (encrypted for your Windows account).
  VB-CABLE and WebView2 are separate programs and stay installed.
#>
[CmdletBinding()]
param(
    [switch]$RemoveData,
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"
$InstallDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$DataDir = Join-Path $env:APPDATA "Mozhi"
$UninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Mozhi"

try {
    # Close Mozhi if it's running from this folder.
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-Sleep -Milliseconds 500

    # If a call was cut off, Windows' default speaker and mic may still be switched:
    # put them back while Mozhi's Python is still here.
    $python = Join-Path $InstallDir "python\python.exe"
    if ((Test-Path $python) -and (Test-Path (Join-Path $DataDir "restore_defaults.json"))) {
        & $python -c "from mozhi.audio.com import com_initialized; from mozhi.audio.defaults import restore_leftover; exec('with com_initialized(): restore_leftover()')" 2>$null
    }

    foreach ($dir in [Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop")) {
        $lnk = Join-Path $dir "Mozhi.lnk"
        if (Test-Path $lnk) { Remove-Item -LiteralPath $lnk -Force }
    }
    if (Test-Path $UninstallKey) { Remove-Item -Path $UninstallKey -Recurse -Force }

    if (-not $RemoveData -and -not $Quiet -and (Test-Path $DataDir)) {
        Write-Host "Your Mozhi settings, glossary and past calls are in $DataDir."
        $answer = Read-Host "Delete them too? Type yes to delete, or press Enter to keep them"
        $RemoveData = $answer.Trim().ToLower() -eq "yes"
    }
    if ($RemoveData -and (Test-Path $DataDir)) { Remove-Item -LiteralPath $DataDir -Recurse -Force }

    # Last: the program folder (this script is already loaded, so it can go too).
    Set-Location $env:TEMP
    Remove-Item -LiteralPath $InstallDir -Recurse -Force
    Write-Host "Mozhi is uninstalled.$(if (-not $RemoveData) { " Your calls and settings were kept in $DataDir." })" -ForegroundColor Green
}
catch {
    Write-Host "Mozhi could not be fully uninstalled: $($_.Exception.Message)" -ForegroundColor Red
    if (-not $Quiet) { Read-Host "Press Enter to close" | Out-Null }
    exit 1
}
if (-not $Quiet) { Read-Host "Press Enter to close" | Out-Null }
