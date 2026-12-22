# Installs a per-user Start Menu shortcut for My Skydive (no admin required).
$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Launcher = Join-Path $ProjectRoot "My Skydive.cmd"
$StartMenu = [Environment]::GetFolderPath("Programs")
$ShortcutPath = Join-Path $StartMenu "My Skydive.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Launcher
$Shortcut.WorkingDirectory = $ProjectRoot
$Shortcut.Description = "My Skydive — personal Windows desktop agent (built on Freefall, MIT)"
$Shortcut.Save()

Write-Host "Installed Start Menu shortcut: $ShortcutPath"
