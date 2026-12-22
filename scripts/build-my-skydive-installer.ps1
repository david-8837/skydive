# Rebuild standalone My Skydive.exe and MySkydive-Setup-0.1.0.exe installer.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Icon = Join-Path $Root "src\freefall\my_skydive\assets\logo.ico"
$Assets = Join-Path $Root "src\freefall\my_skydive\assets"
$Entry = Join-Path $Root "scripts\launch_my_skydive.py"

Write-Host "1/2 Building standalone My Skydive.exe with PyInstaller..."
& $Py -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "My Skydive" `
    --icon "$Icon" `
    --add-data "$Assets;freefall/my_skydive/assets" `
    --collect-all sounddevice `
    --collect-all _sounddevice_data `
    --hidden-import websockets.asyncio.client `
    --hidden-import certifi `
    --hidden-import mss `
    --hidden-import PIL._tkinter_finder `
    "$Entry"

if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed ($LASTEXITCODE)" }

Write-Host "2/2 Compiling MySkydive-Setup-0.1.0.exe with Inno Setup..."
$IsccCandidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($cmd) { $Iscc = $cmd.Source }
}
if (-not $Iscc) { throw "Inno Setup (ISCC.exe) not found." }

& $Iscc (Join-Path $Root "packaging\my_skydive.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compile failed ($LASTEXITCODE)" }

$Out = Join-Path $Root "dist\installer\MySkydive-Setup-0.1.0.exe"
Write-Host "DONE! Installer ready at: $Out"
