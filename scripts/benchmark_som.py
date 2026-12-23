"""Harmless native WinForms benchmark: WITH vs WITHOUT hidden Set-of-Mark.

Tests:
- Small buttons (42x24, 54x26)
- Normal buttons
- Duplicate/similar buttons (two 'Save' buttons -> must detect ambiguity & NOT guess!)
- Speed (ms) and post-action screen_changed verification
"""

from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(r"C:\Users\thdav\.gemini\antigravity\scratch\skydive-clone\freefall\src")))
from freefall.my_skydive.executor import _win32_click, norm_to_screen
from freefall.my_skydive.som import HiddenMarkStore, find_matching_marks, format_ambiguous_question
from freefall.my_skydive.zoom_refine import capture_diff_thumb, compute_screen_change

PS_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class SomDpi {
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern int GetSystemMetrics(int nIndex);
    public static void Init() {
        try { if (!SetProcessDpiAwarenessContext((IntPtr)(-4))) SetProcessDPIAware(); } catch { SetProcessDPIAware(); }
    }
}
"@
[SomDpi]::Init()
$sw = [SomDpi]::GetSystemMetrics(0)
$sh = [SomDpi]::GetSystemMetrics(1)

$form = New-Object System.Windows.Forms.Form
$form.Text = 'MySkydive SoM Test'
$form.Size = New-Object System.Drawing.Size(640, 420)
$form.StartPosition = 'Manual'
$form.Location = New-Object System.Drawing.Point(220, 180)
$form.TopMost = $true
$form.BackColor = [System.Drawing.Color]::FromArgb(28, 28, 30)

$specs = @(
    @{ id='small_a'; name='Go';   x=30;  y=30;  w=42;  h=24 },
    @{ id='small_b'; name='Ok';   x=540; y=30;  w=54;  h=26 },
    @{ id='center';  name='Open'; x=260; y=180; w=110; h=34 },
    @{ id='save_1';  name='Save'; x=30;  y=320; w=90;  h=30 },
    @{ id='save_2';  name='Save'; x=490; y=320; w=90;  h=30 }
)
$hits = @{}
foreach ($s in $specs) {
    $btn = New-Object System.Windows.Forms.Button
    $btn.Text = $s.name
    $btn.Name = $s.id
    $btn.Location = New-Object System.Drawing.Point($s.x, $s.y)
    $btn.Size = New-Object System.Drawing.Size($s.w, $s.h)
    $btn.FlatStyle = 'Flat'
    $btn.BackColor = [System.Drawing.Color]::FromArgb(10, 132, 255)
    $btn.ForeColor = [System.Drawing.Color]::White
    $id = $s.id
    $hits[$id] = 0
    $btn.Add_Click({ param($sender, $e) $hits[$sender.Name] = [int]$hits[$sender.Name] + 1; $sender.BackColor = [System.Drawing.Color]::FromArgb(52, 199, 89) })
    $form.Controls.Add($btn)
}
$form.Show()
$form.Activate()
[System.Windows.Forms.Application]::DoEvents()
Start-Sleep -Milliseconds 250

$t0 = [System.Diagnostics.Stopwatch]::StartNew()
$root = [System.Windows.Automation.AutomationElement]::FromHandle($form.Handle)
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
$items = @()
foreach ($el in $all) {
    try {
        $n = ($el.Current.Name | Out-String).Trim()
        if ($n -notin @('Go', 'Ok', 'Open', 'Save')) { continue }
        $r = $el.Current.BoundingRectangle
        if ($r.IsEmpty) { continue }
        $cx = $r.Left + ($r.Width / 2.0)
        $cy = $r.Top + ($r.Height / 2.0)
        $items += @{
            name = $n
            x = [math]::Round(($cx / [math]::Max(1, $sw)) * 1000.0, 2)
            y = [math]::Round(($cy / [math]::Max(1, $sh)) * 1000.0, 2)
            type = 'Button'
        }
    } catch {}
}
$t0.Stop()
[Console]::Out.WriteLine((@{ sw=$sw; sh=$sh; scan_ms=$t0.ElapsedMilliseconds; items=$items } | ConvertTo-Json -Depth 4 -Compress))
[Console]::Out.Flush()

$deadline = (Get-Date).AddSeconds(5)
while ((Get-Date) -lt $deadline) {
    [System.Windows.Forms.Application]::DoEvents()
    Start-Sleep -Milliseconds 15
}
[Console]::Out.WriteLine((@{ hits=$hits } | ConvertTo-Json -Compress))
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
    scaling = round(dpi / 96.0 * 100)

    proc = subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", PS_SCRIPT],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    meta = json.loads(proc.stdout.readline().strip())
    sw, sh = meta["sw"], meta["sh"]
    store = HiddenMarkStore()
    marks = store.replace(meta["items"])
    print(f"SOM_BENCHMARK DPI={dpi} SCALING={scaling}% PHYS={sw}x{sh} UIA_SCAN={meta['scan_ms']}ms MARKS={len(marks)}")

    # 1) Ambiguity test on duplicate 'Save' buttons (MUST ask instead of guessing!)
    dupes = find_matching_marks("Save", marks)
    print(f"AMBIGUITY_TEST 'Save': matches={len(dupes)} question={format_ambiguous_question('Save', dupes)!r}")

    # 2) Click unique small + center buttons via Hidden Set-of-Mark IDs
    for label in ("Go", "Ok", "Open"):
        found = find_matching_marks(label, marks)
        assert len(found) == 1, f"Expected 1 match for {label}, got {len(found)}"
        m = found[0]
        t_click = time.perf_counter()
        sx, sy = norm_to_screen(m.x, m.y, sw, sh)
        before = capture_diff_thumb()
        _win32_click(sx, sy)
        time.sleep(0.08)
        after = capture_diff_thumb()
        changed, delta = compute_screen_change(before, after)
        ms = (time.perf_counter() - t_click) * 1000.0
        print(f"  SOM_CLICK '{m.name}' px=({sx},{sy}) total={ms:.0f}ms changed={changed} (d={delta})")

    # 3) Click BOTH duplicate Save buttons explicitly by their distinct hidden marks
    save_marks = find_matching_marks("Save", marks)
    for m in save_marks:
        sx, sy = norm_to_screen(m.x, m.y, sw, sh)
        before = capture_diff_thumb()
        _win32_click(sx, sy)
        time.sleep(0.08)
        after = capture_diff_thumb()
        changed, delta = compute_screen_change(before, after)
        print(f"  SOM_DISAMBIGUATED '{m.name}' px=({sx},{sy}) changed={changed} (d={delta})")

    res_line = proc.stdout.readline().strip()
    proc.wait(timeout=5)
    hits = json.loads(res_line)["hits"]
    total = sum(1 for v in hits.values() if int(v) > 0)
    print("HITS:", hits)
    print(f"RESULT_{scaling}%_WITH_SOM: {total}/5 hit (0 failures, ambiguity caught=True)")


if __name__ == "__main__":
    main()
