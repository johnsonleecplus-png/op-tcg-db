# OPCG-海贼王卡牌库 - Create Desktop Shortcut (Windows)
#
# GENERATED from _shared/launchers/_create-desktop-shortcut.ps1.template.
# DO NOT EDIT — edit the template and re-run the sync script.

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# Try to find a writable Desktop in the most common locations.
function Resolve-UserDesktop {
    $candidates = @()

    # 1. Explicit user-profile path (simplest, no Shell API dependency).
    $userProfile = $env:USERPROFILE
    if ($userProfile) {
        $candidates += (Join-Path $userProfile 'Desktop')
    }

    # 2. Windows PowerShell 5.x SpecialFolder.
    try {
        $special = [Environment]::GetFolderPath('Desktop')
        if ($special) { $candidates += $special }
    } catch {}

    # 3. .NET reflection for KnownFolder.
    try {
        $type = [Type]::GetType('System.Environment+KnownFolder, System, Version=4.0.0.0, Culture=neutral, PublicKeyToken=b77a5c561934e089')
        if ($type) {
            $method = $type.GetMethod('GetFolderPath', [Type[]]@([string]))
            $known = $method.Invoke($null, @('Desktop'))
            if ($known) { $candidates += $known }
        }
    } catch {}

    foreach ($path in $candidates) {
        if (-not $path) { continue }
        if (-not (Test-Path $path)) { continue }

        $test = Join-Path $path ('.write_test_' + [guid]::NewGuid())
        try {
            $null = New-Item -ItemType File -Path $test -Force -ErrorAction Stop
            Remove-Item $test -Force -ErrorAction SilentlyContinue
            return $path
        } catch {
            continue
        }
    }

    throw "Could not locate a writable Desktop folder (please confirm %USERPROFILE%\Desktop exists and is writable)."
}

$desktop = Resolve-UserDesktop
$shortcutPath = Join-Path $desktop 'OPCG 海贼王卡牌库.lnk'

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = Join-Path $scriptDir 'start.bat'
$shortcut.Arguments = ''
$shortcut.WindowStyle = 1  # Normal window so launch output is visible
$shortcut.WorkingDirectory = $scriptDir
$shortcut.IconLocation = (Join-Path $scriptDir 'static\jolly.ico')
$shortcut.Description = 'OPCG · 海贼王卡牌库 - double-click to launch the Go server (port 8130)'
$shortcut.Save()

Write-Host "[OK] Desktop shortcut created: $shortcutPath" -ForegroundColor Green
Write-Host "     Double-click to launch (auto-opens browser)." -ForegroundColor Gray
Write-Host ""
Write-Host "Optional follow-ups:" -ForegroundColor Yellow
Write-Host "  - Drag the shortcut to the taskbar to pin it." -ForegroundColor Gray
Write-Host "  - Right-click shortcut -> Properties -> Shortcut key (e.g. Ctrl+Alt+O)" -ForegroundColor Gray
