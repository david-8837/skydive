"""Native Windows UI Automation element finder for My Skydive.

Uses Windows' built-in System.Windows.Automation (zero extra installs) to find
the exact pixel center of named buttons, search bars, tabs, links, and fields
before falling back to Gemini vision grounding.

Safety: Elements marked IsPassword=true are strictly skipped.
"""

from __future__ import annotations

import json
import subprocess
import sys

_PS_SCRIPT = r"""
param([string]$Query, [int]$ScreenW, [int]$ScreenH)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class WinFg {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
}
"@

function Find-Best([System.Windows.Automation.AutomationElement]$Root, [string]$Q) {
    $all = $Root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $best = $null
    $bestScore = 0
    $qLower = $Q.ToLowerInvariant().Trim()
    foreach ($el in $all) {
        try {
            if ($el.Current.IsPassword) { continue }
            $rect = $el.Current.BoundingRectangle
            if ($rect.IsEmpty -or $rect.Width -lt 4 -or $rect.Height -lt 4) { continue }
            $name = ($el.Current.Name | Out-String).Trim()
            if (-not $name) { continue }
            $nLower = $name.ToLowerInvariant()
            $score = 0
            if ($nLower -eq $qLower) { $score = 100 }
            elseif ($nLower.StartsWith($qLower)) { $score = 80 }
            elseif ($nLower.Contains($qLower)) { $score = 60 }
            if ($score -gt $bestScore) {
                $bestScore = $score
                $best = @{
                    name = $name
                    cx = $rect.Left + ($rect.Width / 2.0)
                    cy = $rect.Top + ($rect.Height / 2.0)
                    score = $score
                }
                if ($score -eq 100) { break }
            }
        } catch {}
    }
    return $best
}

$fg = [WinFg]::GetForegroundWindow()
$found = $null
if ($fg -ne [IntPtr]::Zero) {
    try {
        $fgEl = [System.Windows.Automation.AutomationElement]::FromHandle($fg)
        $found = Find-Best $fgEl $Query
    } catch {}
}
if (-not $found) {
    $found = Find-Best ([System.Windows.Automation.AutomationElement]::RootElement) $Query
}
if ($found) {
    $nx = [math]::Max(0, [math]::Min(1000, ($found.cx / [math]::Max(1, $ScreenW)) * 1000.0))
    $ny = [math]::Max(0, [math]::Min(1000, ($found.cy / [math]::Max(1, $ScreenH)) * 1000.0))
    @{ ok = $true; x = [math]::Round($nx, 1); y = [math]::Round($ny, 1); name = $found.name; score = $found.score } | ConvertTo-Json -Compress
} else {
    @{ ok = $false } | ConvertTo-Json -Compress
}
"""


def find_element_center(
    query: str,
    screen_w: int = 1920,
    screen_h: int = 1080,
    timeout_s: float = 3.5,
) -> tuple[float, float, str] | None:
    """Return (norm_x, norm_y, matched_name) on 0-1000 grid, or None if not found."""
    clean = (query or "").strip()
    if not clean or sys.platform != "win32":
        return None
    try:
        # Wrap script block so named arguments bind cleanly in powershell -Command
        wrapped = (
            f"& {{\n{_PS_SCRIPT}\n}} "
            f"-Query {json.dumps(clean)} "
            f"-ScreenW {int(screen_w)} "
            f"-ScreenH {int(screen_h)}"
        )
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                wrapped,
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        if data.get("ok"):
            return float(data["x"]), float(data["y"]), str(data.get("name", ""))
    except Exception:
        pass
    return None
