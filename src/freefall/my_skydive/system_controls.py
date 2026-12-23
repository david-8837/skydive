"""Windows Volume & Screen Brightness controls for MySkydive.

Uses built-in Windows APIs only (zero extra pip installs):
- Brightness: WMI root/WMI WmiMonitorBrightness & WmiMonitorBrightnessMethods
- Volume: Win32 media keys (step up/down/mute) and Windows Core Audio COM for exact %
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
KEYEVENTF_KEYUP = 0x0002

_STEP_DELTA = {
    "little": 8,
    "bit": 8,
    "small": 8,
    "medium": 16,
    "normal": 16,
    "lot": 30,
    "large": 30,
}


def clamp_percent(value: float) -> int:
    return max(0, min(100, int(round(value))))


def resolve_step_delta(amount: str = "medium") -> int:
    clean = (amount or "medium").strip().lower()
    return _STEP_DELTA.get(clean, 16)


def _run_ps(script: str, timeout_s: float = 6.0) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Windows only."
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0:
            err = (proc.stderr or "").strip()
            return False, err or out or f"Exit {proc.returncode}"
        return True, out
    except Exception as exc:
        return False, str(exc)


def _tap_media_key(vk: int, times: int = 1) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    ext = 0x0001  # KEYEVENTF_EXTENDEDKEY (required for reliable media/volume keys)
    for _ in range(max(1, min(50, int(times)))):
        user32.keybd_event(vk, 0, ext, 0)
        time.sleep(0.015)
        user32.keybd_event(vk, 0, ext | KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)


_CORE_AUDIO_CS = r"""
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAudioEndpointVolume {
    int RegisterControlChangeNotify(IntPtr pNotify);
    int UnregisterControlChangeNotify(IntPtr pNotify);
    int GetChannelCount(out uint pnChannelCount);
    int SetMasterVolumeLevel(float fLevelDB, Guid pguidEventContext);
    int SetMasterVolumeLevelScalar(float fLevel, Guid pguidEventContext);
    int GetMasterVolumeLevel(out float pfLevelDB);
    int GetMasterVolumeLevelScalar(out float pfLevel);
    int SetChannelVolumeLevel(uint nChannel, float fLevelDB, Guid pguidEventContext);
    int SetChannelVolumeLevelScalar(uint nChannel, float fLevel, Guid pguidEventContext);
    int GetChannelVolumeLevel(uint nChannel, out float pfLevelDB);
    int GetChannelVolumeLevelScalar(uint nChannel, out float pfLevel);
    int SetMute([MarshalAs(UnmanagedType.Bool)] bool bMute, Guid pguidEventContext);
    int GetMute(out bool pbMute);
}

[Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDevice {
    int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams, out IAudioEndpointVolume ppInterface);
}

[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IMMDeviceEnumerator {
    int EnumAudioEndpoints(int dataFlow, int dwStateMask, out IntPtr ppDevices);
    int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
}

[ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
public class MMDeviceEnumerator {}

public static class SkydiveAudio {
    private static IAudioEndpointVolume Endpoint() {
        var enumerator = (IMMDeviceEnumerator)(new MMDeviceEnumerator());
        IMMDevice dev;
        enumerator.GetDefaultAudioEndpoint(0, 1, out dev);
        var iid = typeof(IAudioEndpointVolume).GUID;
        IAudioEndpointVolume vol;
        dev.Activate(ref iid, 23, IntPtr.Zero, out vol);
        return vol;
    }
    public static int GetPercent() {
        float lvl;
        Endpoint().GetMasterVolumeLevelScalar(out lvl);
        return (int)Math.Round(lvl * 100.0f);
    }
    public static void SetPercent(int pct) {
        float clamped = Math.Max(0, Math.Min(100, pct)) / 100.0f;
        var ep = Endpoint();
        ep.SetMute(false, Guid.Empty);
        ep.SetMasterVolumeLevelScalar(clamped, Guid.Empty);
    }
    public static void SetMute(bool mute) {
        Endpoint().SetMute(mute, Guid.Empty);
    }
}
"@
"""


def get_brightness() -> int | None:
    ok, out = _run_ps(
        "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | "
        "Select-Object -First 1 -ExpandProperty CurrentBrightness"
    )
    if ok and out:
        try:
            return clamp_percent(float(out.splitlines()[0].strip()))
        except ValueError:
            return None
    return None


def set_brightness(
    action: str = "set",
    *,
    percent: float | None = None,
    amount: str = "medium",
) -> tuple[bool, str]:
    """Control Windows screen brightness: set exact %, increase, or decrease."""
    act = (action or "set").strip().lower()
    if act in ("set", "exact") or (percent is not None and act not in ("up", "increase", "down", "decrease")):
        if percent is None:
            return False, "Missing brightness percentage."
        target = clamp_percent(percent)
    elif act in ("up", "increase", "raise", "brighter"):
        cur = get_brightness()
        if cur is None:
            return False, "Could not read current screen brightness."
        target = clamp_percent(cur + resolve_step_delta(amount))
    elif act in ("down", "decrease", "lower", "dim", "dimmer"):
        cur = get_brightness()
        if cur is None:
            return False, "Could not read current screen brightness."
        target = clamp_percent(cur - resolve_step_delta(amount))
    else:
        return False, f"Unknown brightness action: {action}"

    ok, err = _run_ps(
        f"$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1; "
        f"if (-not $m) {{ throw 'No WMI brightness monitor found' }}; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target}}} | Out-Null"
    )
    if not ok:
        return False, f"Could not change brightness: {err[:120]}"
    return True, f"Brightness set to {target}%."


def get_volume() -> int | None:
    ok, out = _run_ps(_CORE_AUDIO_CS + "\n[SkydiveAudio]::GetPercent()")
    if ok and out:
        try:
            return clamp_percent(float(out.splitlines()[-1].strip()))
        except ValueError:
            return None
    return None


def set_volume(
    action: str = "set",
    *,
    percent: float | None = None,
    amount: str = "medium",
) -> tuple[bool, str]:
    """Control Windows master volume: set exact %, increase, decrease, mute, or unmute."""
    act = (action or "set").strip().lower()
    if act == "mute":
        ok, _ = _run_ps(_CORE_AUDIO_CS + "\n[SkydiveAudio]::SetMute($true)")
        if not ok:
            _tap_media_key(VK_VOLUME_MUTE, 1)
        return True, "Muted volume."
    if act == "unmute":
        ok, _ = _run_ps(_CORE_AUDIO_CS + "\n[SkydiveAudio]::SetMute($false)")
        if not ok:
            _tap_media_key(VK_VOLUME_MUTE, 1)
        return True, "Unmuted volume."
    if act in ("up", "increase", "raise", "louder"):
        delta = resolve_step_delta(amount)
        cur = get_volume()
        if cur is not None:
            target = clamp_percent(cur + delta)
            ok, _ = _run_ps(_CORE_AUDIO_CS + f"\n[SkydiveAudio]::SetPercent({target})")
            if ok:
                return True, f"Volume set to {target}%."
        _tap_media_key(VK_VOLUME_UP, max(1, delta // 2))
        return True, f"Turned volume up ({amount})."
    if act in ("down", "decrease", "lower", "quieter", "softer"):
        delta = resolve_step_delta(amount)
        cur = get_volume()
        if cur is not None:
            target = clamp_percent(cur - delta)
            ok, _ = _run_ps(_CORE_AUDIO_CS + f"\n[SkydiveAudio]::SetPercent({target})")
            if ok:
                return True, f"Volume set to {target}%."
        _tap_media_key(VK_VOLUME_DOWN, max(1, delta // 2))
        return True, f"Turned volume down ({amount})."
    if percent is not None:
        target = clamp_percent(percent)
        ok, err = _run_ps(_CORE_AUDIO_CS + f"\n[SkydiveAudio]::SetPercent({target})")
        if ok:
            return True, f"Volume set to {target}%."
        return False, f"Could not set volume: {err[:120]}"
    return False, f"Unknown volume action: {action}"


# --- Media Playback Controls ---
_MEDIA_VKS = {
    "play_pause": (0xB3, "Toggled play/pause."),
    "play": (0xB3, "Toggled play/pause."),
    "pause": (0xB3, "Toggled play/pause."),
    "next": (0xB0, "Skipped to next track."),
    "next_track": (0xB0, "Skipped to next track."),
    "previous": (0xB1, "Went to previous track."),
    "prev": (0xB1, "Went to previous track."),
    "previous_track": (0xB1, "Went to previous track."),
    "stop": (0xB2, "Stopped playback."),
}


def _get_media_playback_state() -> str | None:
    """Return 'Playing', 'Paused', or None if Windows SMTC status is unavailable."""
    if sys.platform != "win32":
        return None
    ps = (
        "$ErrorActionPreference='SilentlyContinue';"
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
        "$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | "
        "Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
        "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0];"
        "function Await($op, $type) { "
        "$t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(800) | Out-Null; $t.Result };"
        "$mgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, "
        "Windows.Media.Control, ContentType=WindowsRuntime];"
        "$mgr = Await ($mgrType::RequestAsync()) $mgrType;"
        "$s = if ($mgr) { $mgr.GetCurrentSession() } else { $null };"
        "if ($s) { $s.GetPlaybackInfo().PlaybackStatus.ToString() }"
    )
    ok, out = _run_ps(ps, timeout_s=2.5)
    val = (out or "").strip() if ok else ""
    return val if val in ("Playing", "Paused", "Stopped", "Opened", "Changing") else None


def media_control(action: str) -> tuple[bool, str]:
    """Send a global Windows media key, checking live state for explicit play/pause."""
    act = (action or "").strip().lower().replace(" ", "_")
    mapped = _MEDIA_VKS.get(act)
    if mapped is None:
        return False, f"Unknown media action: {action}"
    if act == "pause":
        st = _get_media_playback_state()
        if st == "Paused":
            return True, "Already paused."
    elif act == "play":
        st = _get_media_playback_state()
        if st == "Playing":
            return True, "Already playing."
    vk, reply = mapped
    _tap_media_key(vk, 1)
    if act == "pause":
        return True, "Paused playback."
    if act == "play":
        return True, "Started playback."
    return True, reply


# --- Native System Info (Battery & Time) ---
def get_battery_status() -> str:
    if sys.platform != "win32":
        return "Battery info is available on Windows only."

    class _SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_byte),
            ("BatteryFlag", ctypes.c_byte),
            ("BatteryLifePercent", ctypes.c_byte),
            ("SystemStatusFlag", ctypes.c_byte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    st = _SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return "Could not read battery status."
    pct = int(st.BatteryLifePercent)
    if pct == 255 or pct < 0:
        return "No battery detected (plugged in desktop)."
    charging = "charging" if st.ACLineStatus == 1 else "on battery"
    return f"Battery is at {pct}% ({charging})."


def get_system_info(topic: str = "all") -> tuple[bool, str]:
    t = (topic or "all").strip().lower()
    now_str = time.strftime("%I:%M %p, %A %d %b %Y")
    if t in ("time", "date", "clock"):
        return True, f"It's {now_str}."
    if t in ("battery", "power"):
        return True, get_battery_status()
    return True, f"{get_battery_status()} Current time: {now_str}."


# --- Quick Windows Settings / Lock ---
_QUICK_SETTINGS = {
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "night_light": "ms-settings:nightlight",
    "night light": "ms-settings:nightlight",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "battery": "ms-settings:batterysaver",
}


def open_quick_setting(setting: str) -> tuple[bool, str]:
    import os

    key = (setting or "").strip().lower()
    if key in ("lock", "lock_screen", "lock screen"):
        if sys.platform != "win32":
            return False, "Windows only."
        ctypes.windll.user32.LockWorkStation()
        return True, "Locked your screen."
    uri = _QUICK_SETTINGS.get(key)
    if not uri:
        return False, f"Unknown quick setting: {setting}"
    try:
        os.startfile(uri)
        return True, f"Opened {key} settings."
    except Exception as exc:
        return False, f"Could not open {key} settings: {exc}"
