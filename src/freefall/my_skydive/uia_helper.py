"""Fast persistent Windows UI Automation worker for My Skydive.

Keeps ONE lightweight PowerShell/.NET System.Windows.Automation process alive
in the background (zero per-click cold start, zero extra pip installs).
Communicates over stdin/stdout JSON lines so exact button/search-bar/tab lookups
finish in milliseconds instead of seconds.

Safety:
- Elements marked IsPassword=true are strictly skipped.
- Bounded timeout per lookup so clicks NEVER stall.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading

UIA_QUERY_TIMEOUT_S = 2.5


def _readline_with_timeout(proc: subprocess.Popen, timeout_s: float = UIA_QUERY_TIMEOUT_S) -> str | None:
    """Read one stdout line from `proc` with a strict timeout (returns None on timeout/EOF)."""
    if proc.stdout is None:
        return None
    q: queue.Queue[str | None] = queue.Queue(maxsize=1)

    def _reader() -> None:
        try:
            q.put(proc.stdout.readline())
        except Exception:
            q.put(None)

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    try:
        return q.get(timeout=timeout_s)
    except queue.Empty:
        return None

_WORKER_SCRIPT = r"""
$ErrorActionPreference = "SilentlyContinue"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class SkydiveFg {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string lpClassName, string lpWindowName);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiContext);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    public static void EnableDpiAwareness() {
        try {
            if (!SetProcessDpiAwarenessContext((IntPtr)(-4))) {
                SetProcessDPIAware();
            }
        } catch {
            try { SetProcessDPIAware(); } catch {}
        }
    }
}
"@
[SkydiveFg]::EnableDpiAwareness()

function Find-BestElement([System.Windows.Automation.AutomationElement]$Root, [string]$Q, [int]$ScreenW, [int]$ScreenH) {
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
            if ($score -gt 0) {
                # Prefer clickable interactive controls over giant containers
                $ct = $el.Current.ControlType.ProgrammaticName
                if ($ct -match "Button|Edit|Hyperlink|MenuItem|TabItem|ComboBox|ListItem|CheckBox") {
                    $score += 10
                }
                if ($rect.Width -gt ($ScreenW * 0.85) -and $rect.Height -gt ($ScreenH * 0.85)) {
                    $score -= 40
                }
                if ($score -gt $bestScore) {
                    $bestScore = $score
                    $best = @{
                        el = $el
                        name = $name
                        cx = $rect.Left + ($rect.Width / 2.0)
                        cy = $rect.Top + ($rect.Height / 2.0)
                        score = $score
                    }
                    if ($score -ge 110) { break }
                }
            }
        } catch {}
    }
    return $best
}

function List-InteractiveElements([System.Windows.Automation.AutomationElement]$Root, [int]$ScreenW, [int]$ScreenH, [int]$MaxItems) {
    $all = $Root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $items = @()
    $seen = @{}
    foreach ($el in $all) {
        try {
            if ($el.Current.IsPassword) { continue }
            if ($el.Current.IsOffscreen) { continue }
            $ct = $el.Current.ControlType.ProgrammaticName
            if ($ct -notmatch "Button|Edit|Hyperlink|MenuItem|TabItem|ComboBox|ListItem|CheckBox") { continue }
            $rect = $el.Current.BoundingRectangle
            if ($rect.IsEmpty -or $rect.Width -lt 12 -or $rect.Height -lt 12) { continue }
            if ($rect.Width -gt ($ScreenW * 0.85) -and $rect.Height -gt ($ScreenH * 0.85)) { continue }
            $cx = $rect.Left + ($rect.Width / 2.0)
            $cy = $rect.Top + ($rect.Height / 2.0)
            if ($cx -lt 0 -or $cy -lt 0 -or $cx -gt $ScreenW -or $cy -gt $ScreenH) { continue }
            $key = "$([math]::Round($cx / 18))_$([math]::Round($cy / 18))"
            if ($seen.ContainsKey($key)) { continue }
            $seen[$key] = $true
            $name = ($el.Current.Name | Out-String).Trim()
            $shortType = ($ct -replace '^ControlType\.', '')
            if (-not $name) {
                switch ($shortType) {
                    "Button"    { $name = "button" }
                    "Hyperlink" { $name = "link" }
                    "Edit"      { $name = "text box" }
                    "ComboBox"  { $name = "dropdown" }
                    "TabItem"   { $name = "tab" }
                    "MenuItem"  { $name = "menu item" }
                    "CheckBox"  { $name = "checkbox" }
                    "ListItem"  { $name = "item" }
                    default     { $name = "item" }
                }
            }
            if ($name.Length -gt 60) { $name = $name.Substring(0, 60) }
            $nx = [math]::Round([math]::Max(0, [math]::Min(1000, ($cx / [math]::Max(1, $ScreenW)) * 1000.0)), 1)
            $ny = [math]::Round([math]::Max(0, [math]::Min(1000, ($cy / [math]::Max(1, $ScreenH)) * 1000.0)), 1)
            $items += @{ name = $name; x = $nx; y = $ny; type = $shortType }
        } catch {}
    }
    return $items | Sort-Object @{Expression={[double]$_.y}}, @{Expression={[double]$_.x}} | Select-Object -First $MaxItems
}

[Console]::Out.WriteLine('{"ready":true}')
[Console]::Out.Flush()

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $line = $line.Trim()
    if (-not $line) { continue }
    if ($line -eq "__EXIT__") { break }
    try {
        $req = $line | ConvertFrom-Json
        $sw = [int]$req.screen_w
        $sh = [int]$req.screen_h
        $fg = [SkydiveFg]::GetForegroundWindow()
        if ($req.op -eq "list") {
            $maxN = if ($req.max_items) { [int]$req.max_items } else { 130 }
            $list = @()
            $seenGlobal = @{}
            function Add-Unique($arr) {
                foreach ($it in $arr) {
                    $k = "$([math]::Round([double]$it.x / 18))_$([math]::Round([double]$it.y / 18))"
                    if (-not $seenGlobal.ContainsKey($k)) {
                        $seenGlobal[$k] = $true
                        $script:list += $it
                    }
                }
            }
            # 1) Active foreground window controls
            if ($fg -ne [IntPtr]::Zero) {
                try {
                    $fgEl = [System.Windows.Automation.AutomationElement]::FromHandle($fg)
                    $fgItems = @(List-InteractiveElements $fgEl $sw $sh $maxN)
                    Add-Unique $fgItems
                } catch {}
            }
            # 2) Windows Taskbar (Start button, pinned/open apps) so it's always clickable
            $tb = [SkydiveFg]::FindWindowW("Shell_TrayWnd", $null)
            if ($tb -ne [IntPtr]::Zero -and $tb -ne $fg) {
                try {
                    $tbEl = [System.Windows.Automation.AutomationElement]::FromHandle($tb)
                    $tbItems = @(List-InteractiveElements $tbEl $sw $sh 16)
                    Add-Unique $tbItems
                } catch {}
            }
            # 3) Desktop icons when Desktop is focused or active window has few controls
            if ($list.Count -lt 8) {
                $pm = [SkydiveFg]::FindWindowW("Progman", "Program Manager")
                if ($pm -ne [IntPtr]::Zero -and $pm -ne $fg) {
                    try {
                        $pmEl = [System.Windows.Automation.AutomationElement]::FromHandle($pm)
                        $pmItems = @(List-InteractiveElements $pmEl $sw $sh 24)
                        Add-Unique $pmItems
                    } catch {}
                }
            }
            $list = @($list | Select-Object -First $maxN)
            $resp = @{ ok = $true; items = $list } | ConvertTo-Json -Depth 4 -Compress
        } else {
            $q = [string]$req.query
            $found = $null
            if ($fg -ne [IntPtr]::Zero) {
                try {
                    $fgEl = [System.Windows.Automation.AutomationElement]::FromHandle($fg)
                    $found = Find-BestElement $fgEl $q $sw $sh
                } catch {}
            }
            if (-not $found) {
                $tb = [SkydiveFg]::FindWindowW("Shell_TrayWnd", $null)
                if ($tb -ne [IntPtr]::Zero) {
                    try {
                        $tbEl = [System.Windows.Automation.AutomationElement]::FromHandle($tb)
                        $found = Find-BestElement $tbEl $q $sw $sh
                    } catch {}
                }
            }
            if (-not $found) {
                $pm = [SkydiveFg]::FindWindowW("Progman", "Program Manager")
                if ($pm -ne [IntPtr]::Zero) {
                    try {
                        $pmEl = [System.Windows.Automation.AutomationElement]::FromHandle($pm)
                        $found = Find-BestElement $pmEl $q $sw $sh
                    } catch {}
                }
            }
            if ($found) {
                $nx = [math]::Max(0, [math]::Min(1000, ($found.cx / [math]::Max(1, $sw)) * 1000.0))
                $ny = [math]::Max(0, [math]::Min(1000, ($found.cy / [math]::Max(1, $sh)) * 1000.0))
                $invoked = $false
                if ($req.op -eq "invoke" -and $found.el) {
                    try {
                        $pat = $null
                        if ($found.el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
                            ([System.Windows.Automation.InvokePattern]$pat).Invoke()
                            $invoked = $true
                        }
                    } catch {}
                }
                $resp = @{ ok = $true; invoked = $invoked; x = [math]::Round($nx, 1); y = [math]::Round($ny, 1); name = $found.name; score = $found.score } | ConvertTo-Json -Compress
            } else {
                $resp = '{"ok":false}'
            }
        }
    } catch {
        $resp = '{"ok":false}'
    }
    [Console]::Out.WriteLine($resp)
    [Console]::Out.Flush()
}
"""


class PersistentUIAWorker:
    """Thread-safe persistent background UI Automation lookup worker."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._ready = False

    def warm_up(self) -> None:
        """Start the worker in the background so the first click is already instant."""
        if sys.platform != "win32":
            return
        threading.Thread(target=self._ensure_started, daemon=True).start()

    def _ensure_started(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._ready:
                return True
            self._stop_locked()
            try:
                self._proc = subprocess.Popen(
                    ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WORKER_SCRIPT],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                    creationflags=0x08000000,  # CREATE_NO_WINDOW
                )
                ready_line = self._proc.stdout.readline() if self._proc.stdout else ""
                if ready_line and '"ready":true' in ready_line:
                    self._ready = True
                    return True
            except Exception:
                pass
            self._stop_locked()
            return False

    def find(self, query: str, screen_w: int = 1920, screen_h: int = 1080) -> tuple[float, float, str] | None:
        clean = (query or "").strip()
        if not clean or sys.platform != "win32":
            return None
        if not self._ready:
            # Don't block a click waiting on cold startup; warm up for next click
            self.warm_up()
            return None
        with self._lock:
            if self._proc is None or self._proc.poll() is not None or not self._proc.stdin or not self._proc.stdout:
                self._ready = False
                return None
            try:
                payload = json.dumps({"query": clean, "screen_w": int(screen_w), "screen_h": int(screen_h)})
                self._proc.stdin.write(payload + "\n")
                self._proc.stdin.flush()
                line = _readline_with_timeout(self._proc, UIA_QUERY_TIMEOUT_S)
                if not line:
                    self._stop_locked()
                    return None
                data = json.loads(line.strip())
                if data.get("ok"):
                    return float(data["x"]), float(data["y"]), str(data.get("name", ""))
                return None
            except Exception:
                self._stop_locked()
                return None

    def list_elements(self, screen_w: int = 1920, screen_h: int = 1080, max_items: int = 130) -> list[dict]:
        """List visible interactive controls in the foreground window for numbered labels."""
        if sys.platform != "win32":
            return []
        if not self._ready:
            if not self._ensure_started():
                return []
        with self._lock:
            if self._proc is None or self._proc.poll() is not None or not self._proc.stdin or not self._proc.stdout:
                self._ready = False
                return []
            try:
                payload = json.dumps({
                    "op": "list",
                    "screen_w": int(screen_w),
                    "screen_h": int(screen_h),
                    "max_items": int(max_items),
                })
                self._proc.stdin.write(payload + "\n")
                self._proc.stdin.flush()
                line = _readline_with_timeout(self._proc, UIA_QUERY_TIMEOUT_S)
                if not line:
                    self._stop_locked()
                    return []
                data = json.loads(line.strip())
                if data.get("ok") and isinstance(data.get("items"), list):
                    return data["items"]
                return []
            except Exception:
                self._stop_locked()
                return []

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.write("__EXIT__\n")
                proc.stdin.flush()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass

    def invoke(self, query: str, screen_w: int = 1920, screen_h: int = 1080) -> tuple[bool, float, float, str] | None:
        """Jiwa-style native UIA InvokePattern.Invoke() by element name (returns None if unavailable)."""
        q = (query or "").strip()
        if not q or sys.platform != "win32":
            return None
        if not self._ready:
            if not self._ensure_started():
                return None
        with self._lock:
            if not self._proc or not self._proc.stdin or not self._proc.stdout:
                return None
            try:
                payload = json.dumps({
                    "op": "invoke",
                    "query": q,
                    "screen_w": int(screen_w),
                    "screen_h": int(screen_h),
                })
                self._proc.stdin.write(payload + "\n")
                self._proc.stdin.flush()
                line = _readline_with_timeout(self._proc, UIA_QUERY_TIMEOUT_S)
                if not line:
                    self._stop_locked()
                    return None
                data = json.loads(line.strip())
                if data.get("ok"):
                    return (bool(data.get("invoked")), float(data["x"]), float(data["y"]), str(data.get("name", q)))
                return None
            except Exception:
                self._stop_locked()
                return None

    def stop(self) -> None:
        with self._lock:
            self._stop_locked()


# Shared singleton worker warmed up when Live mode starts
_SHARED_WORKER = PersistentUIAWorker()


def warm_up_uia() -> None:
    _SHARED_WORKER.warm_up()


def stop_uia() -> None:
    _SHARED_WORKER.stop()


def clean_uia_target(query: str) -> str:
    """Strip filler words (e.g. 'the search button' -> 'search') so UIA matches more reliably."""
    import re

    q = (query or "").strip().strip("\"'")
    if not q:
        return ""
    q = re.sub(r"^(?:the|a|an|click(?:\s+on)?|tap(?:\s+on)?|press)\s+", "", q, flags=re.I)
    q = re.sub(
        r"\s+(?:button|icon|tab|bar|link|field|box|input|menu\s+item|option|checkbox|tile)$",
        "",
        q,
        flags=re.I,
    )
    return q.strip() or (query or "").strip()


def find_element_center(
    query: str,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> tuple[float, float, str] | None:
    """Instant UIA element lookup with filler-word cleanup (returns None if still warming up)."""
    raw = (query or "").strip()
    if not raw:
        return None
    hit = _SHARED_WORKER.find(raw, screen_w=screen_w, screen_h=screen_h)
    if hit is not None:
        return hit
    cleaned = clean_uia_target(raw)
    if cleaned and cleaned.lower() != raw.lower():
        return _SHARED_WORKER.find(cleaned, screen_w=screen_w, screen_h=screen_h)
    return None


def list_interactive_elements(
    screen_w: int = 1920,
    screen_h: int = 1080,
    max_items: int = 130,
) -> list[dict]:
    """List visible clickable elements in the foreground window for the numbered overlay."""
    return _SHARED_WORKER.list_elements(screen_w=screen_w, screen_h=screen_h, max_items=max_items)


def invoke_element(
    query: str,
    screen_w: int = 1920,
    screen_h: int = 1080,
) -> tuple[bool, float, float, str] | None:
    """Try Jiwa-style native UIA InvokePattern.Invoke() first (returns (invoked, x, y, name) or None)."""
    raw = (query or "").strip()
    if not raw:
        return None
    hit = _SHARED_WORKER.invoke(raw, screen_w=screen_w, screen_h=screen_h)
    if hit is not None:
        return hit
    cleaned = clean_uia_target(raw)
    if cleaned and cleaned.lower() != raw.lower():
        return _SHARED_WORKER.invoke(cleaned, screen_w=screen_w, screen_h=screen_h)
    return None
