"""Full-screen harmless 30-button random-placement, varied-size & shape benchmark for MySkydive."""

from __future__ import annotations

import ctypes
import json
import random
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(r"C:\Users\thdav\.gemini\antigravity\scratch\skydive-clone\freefall\src")))
from freefall.my_skydive.executor import _win32_click, norm_to_screen
from freefall.my_skydive.som import HiddenMarkStore, find_matching_marks
from freefall.my_skydive.zoom_refine import capture_diff_thumb, compute_screen_change


def generate_30_buttons(area_w: int = 1860, area_h: int = 960, seed: int = 3030) -> list[dict]:
    rng = random.Random(seed)
    templates = [
        ("Sq1",     26, 26, "rect"),
        ("Sq2",     30, 30, "rect"),
        ("Sq3",     34, 34, "circle"),
        ("Sq4",     38, 38, "circle"),
        ("Bar1",    42, 22, "rect"),
        ("Bar2",    48, 22, "pill"),
        ("Circ1",   44, 44, "circle"),
        ("Circ2",   52, 52, "circle"),
        ("Circ3",   64, 64, "circle"),
        ("Circ4",   76, 76, "circle"),
        ("OvalH1",  88, 34, "oval"),
        ("OvalH2", 114, 42, "oval"),
        ("OvalH3", 136, 48, "oval"),
        ("OvalV1",  40, 82, "oval"),
        ("OvalV2",  48, 96, "oval"),
        ("Pill1",   72, 26, "pill"),
        ("Pill2",   96, 30, "pill"),
        ("Pill3",  124, 36, "pill"),
        ("Pill4",  152, 40, "pill"),
        ("Wide1",  175, 24, "rect"),
        ("Wide2",  210, 26, "pill"),
        ("Tall1",   36, 92, "rect"),
        ("Tall2",   44,110, "pill"),
        ("Med1",    96, 40, "rect"),
        ("Med2",   118, 46, "rect"),
        ("Card1",  140, 62, "pill"),
        ("Card2",  164, 70, "rect"),
        ("Chip1",   62, 24, "pill"),
        ("Chip2",   78, 28, "oval"),
        ("Action", 128, 42, "oval"),
    ]
    placed: list[dict] = []
    pad = 16
    for name, w, h, shape in templates:
        ok = False
        for _ in range(800):
            x = rng.randint(24, max(40, area_w - w - 24))
            y = rng.randint(24, max(40, area_h - h - 24))
            if all(
                (x + w + pad <= p["x"] or p["x"] + p["w"] + pad <= x or
                 y + h + pad <= p["y"] or p["y"] + p["h"] + pad <= y)
                for p in placed
            ):
                placed.append({"name": name, "x": x, "y": y, "w": w, "h": h, "shape": shape})
                ok = True
                break
        if not ok:
            raise RuntimeError(f"Could not place {name}")
    return placed


def build_ps_script(buttons: list[dict]) -> str:
    btn_json = json.dumps(buttons)
    return rf"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Som30Dpi {{
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern int GetSystemMetrics(int nIndex);
    public static void Init() {{
        try {{ if (!SetProcessDpiAwarenessContext((IntPtr)(-4))) SetProcessDPIAware(); }} catch {{ SetProcessDPIAware(); }}
    }}
}}
"@
[Som30Dpi]::Init()
$sw = [Som30Dpi]::GetSystemMetrics(0)
$sh = [Som30Dpi]::GetSystemMetrics(1)

$specs = '{btn_json}' | ConvertFrom-Json
$form = New-Object System.Windows.Forms.Form
$form.Text = 'MySkydive Full-Screen 30-Button Test'
$form.WindowState = 'Maximized'
$form.TopMost = $true
$form.BackColor = [System.Drawing.Color]::FromArgb(20, 20, 24)

$hits = @{{}}
foreach ($s in $specs) {{
    $btn = New-Object System.Windows.Forms.Button
    $btn.Text = $s.name
    $btn.Name = $s.name
    $btn.Location = New-Object System.Drawing.Point([int]$s.x, [int]$s.y)
    $btn.Size = New-Object System.Drawing.Size([int]$s.w, [int]$s.h)
    $btn.FlatStyle = 'Flat'
    $btn.FlatAppearance.BorderSize = 0
    $btn.BackColor = [System.Drawing.Color]::FromArgb(10, 132, 255)
    $btn.ForeColor = [System.Drawing.Color]::White
    $btn.Font = New-Object System.Drawing.Font('Segoe UI', 7.5, [System.Drawing.FontStyle]::Bold)

    if ($s.shape -eq 'circle' -or $s.shape -eq 'oval') {{
        $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
        $gp.AddEllipse(0, 0, [int]$s.w, [int]$s.h)
        $btn.Region = New-Object System.Drawing.Region($gp)
    }} elseif ($s.shape -eq 'pill') {{
        $gp = New-Object System.Drawing.Drawing2D.GraphicsPath
        $r = [int]([math]::Min([int]$s.w, [int]$s.h) / 2)
        $d = $r * 2
        $gp.AddArc(0, 0, $d, $d, 180, 90)
        $gp.AddArc([int]$s.w - $d, 0, $d, $d, 270, 90)
        $gp.AddArc([int]$s.w - $d, [int]$s.h - $d, $d, $d, 0, 90)
        $gp.AddArc(0, [int]$s.h - $d, $d, $d, 90, 90)
        $gp.CloseFigure()
        $btn.Region = New-Object System.Drawing.Region($gp)
    }}

    $hits[$s.name] = 0
    $btn.Add_Click({{ param($sender, $e) $hits[$sender.Name] = [int]$hits[$sender.Name] + 1; $sender.BackColor = [System.Drawing.Color]::FromArgb(52, 199, 89) }})
    $form.Controls.Add($btn)
}}

$form.Show()
$form.Activate()
[System.Windows.Forms.Application]::DoEvents()
Start-Sleep -Milliseconds 350

$names = @($specs | ForEach-Object {{ $_.name }})
$t0 = [System.Diagnostics.Stopwatch]::StartNew()
$root = [System.Windows.Automation.AutomationElement]::FromHandle($form.Handle)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$items = @()
foreach ($el in $all) {{
    try {{
        $n = ($el.Current.Name | Out-String).Trim()
        if ($n -notin $names) {{ continue }}
        $r = $el.Current.BoundingRectangle
        if ($r.IsEmpty) {{ continue }}
        $cx = $r.Left + ($r.Width / 2.0)
        $cy = $r.Top + ($r.Height / 2.0)
        $items += @{{
            name = $n
            x = [math]::Round(($cx / [math]::Max(1, $sw)) * 1000.0, 2)
            y = [math]::Round(($cy / [math]::Max(1, $sh)) * 1000.0, 2)
            type = 'Button'
        }}
    }} catch {{}}
}}
$t0.Stop()
[Console]::Out.WriteLine((@{{ sw=$sw; sh=$sh; scan_ms=$t0.ElapsedMilliseconds; items=$items }} | ConvertTo-Json -Depth 4 -Compress))
[Console]::Out.Flush()

$deadline = (Get-Date).AddSeconds(9)
while ((Get-Date) -lt $deadline) {{
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 12
}}
[Console]::Out.WriteLine((@{{ hits=$hits }} | ConvertTo-Json -Compress))
[Console]::Out.Flush()
$form.Close()
"""


def main() -> None:
    u = ctypes.windll.user32
    try:
        u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        u.SetProcessDPIAware()
    dpi = u.GetDpiForSystem()
    sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    scaling = round(dpi / 96.0 * 100)

    buttons = generate_30_buttons(area_w=sw - 60, area_h=sh - 120)
    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", build_ps_script(buttons)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = proc.stdout.readline().strip()
    if not line:
        print("STDERR:", proc.stderr.read())
        return
    meta = json.loads(line)
    store = HiddenMarkStore()
    marks = store.replace(meta["items"])
    print(f"FULLSCREEN_30_BENCHMARK DPI={dpi} SCALING={scaling}% PHYS={sw}x{sh} UIA_SCAN={meta['scan_ms']}ms FOUND={len(marks)}/30")

    times: list[float] = []
    verified_changes = 0
    for b in buttons:
        found = find_matching_marks(b["name"], marks)
        if len(found) != 1:
            print(f"  MISS {b['name']:8s} matches={len(found)}")
            continue
        m = found[0]
        t_c = time.perf_counter()
        sx, sy = norm_to_screen(m.x, m.y, sw, sh)
        before = capture_diff_thumb()
        _win32_click(sx, sy)
        time.sleep(0.05)
        after = capture_diff_thumb()
        changed, delta = compute_screen_change(before, after)
        ms = (time.perf_counter() - t_c) * 1000.0
        times.append(ms)
        if changed:
            verified_changes += 1
        print(f"  {b['name']:7s} {b['shape']:6s} {b['w']:3d}x{b['h']:3d} px=({sx:4d},{sy:4d}) {ms:4.0f}ms changed={changed} (d={delta:.3f})")

    res_line = proc.stdout.readline().strip()
    proc.wait(timeout=8)
    hits = json.loads(res_line)["hits"]
    total_hits = sum(1 for v in hits.values() if int(v) > 0)
    misses = [k for k, v in hits.items() if int(v) == 0]
    avg_ms = sum(times) / max(1, len(times))
    print(f"\nFULLSCREEN 30-BUTTON SUMMARY ({scaling}% scaling):")
    print(f"  HIT RATE: {total_hits}/30 ({total_hits/30*100:.1f}%)")
    print(f"  UIA SCAN: {meta['scan_ms']} ms")
    print(f"  AVG CLICK+VERIFY: {avg_ms:.0f} ms")
    print(f"  VERIFIED CHANGED: {verified_changes}/30")
    print(f"  FAILURES: {misses if misses else 'None'}")


if __name__ == "__main__":
    main()
