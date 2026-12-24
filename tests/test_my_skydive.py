"""Tests for My Skydive settings, safety, hotkeys, teach mode, and runner."""

from __future__ import annotations

from typing import AsyncIterator, Sequence

from freefall.my_skydive.executor import execute_actions, norm_to_screen, parse_action_commands
from freefall.my_skydive.hotkeys import MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, DoubleEscDetector, parse_shortcut
from freefall.my_skydive.live_session import _append_stream_text
from freefall.my_skydive.overlay import parse_teach_commands
from freefall.my_skydive.runner import build_provider, build_system_prompt, requires_confirmation, run_request
from freefall.my_skydive.settings import (
    ACTION_SPEED_DELAYS,
    AppSettings,
    get_api_key,
    load_settings,
    save_settings,
    set_external_api_key,
)
from freefall.providers.base import Frame, Message, StreamTiming, ToolSpec


class FakeGeminiLikeProvider:
    def __init__(self, reply: str):
        self.reply = reply
        self.timing = StreamTiming()
        self.seen_messages: list[Message] = []

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.seen_messages = list(messages)
        yield self.reply


def test_settings_roundtrip_and_normalization(tmp_path):
    p = tmp_path / "settings.json"
    s = AppSettings(
        provider="gemini",
        model="gemini-3.1-flash-lite",
        model_speed="Fastest",
        action_speed="Deliberate",
        custom_instructions="Always save exports to Reports.",
        global_shortcut="Ctrl+Shift+Space",
        note_text_color="#00FF88",
        mode="show_me",
    )
    save_settings(s, path=p)
    loaded = load_settings(path=p)
    assert loaded.provider == "gemini"
    assert loaded.model == "gemini-3.1-flash-lite"
    assert loaded.model_speed == "Fastest"
    assert loaded.action_speed == "Deliberate"
    assert loaded.custom_instructions == "Always save exports to Reports."
    assert loaded.global_shortcut == "Ctrl+Shift+Space"
    assert loaded.note_text_color == "#00FF88"
    assert loaded.mode == "show_me"


def test_action_speed_ordering():
    assert ACTION_SPEED_DELAYS["Deliberate"] > ACTION_SPEED_DELAYS["Balanced"] > ACTION_SPEED_DELAYS["Fast"] > 0


def test_external_api_key_lookup_prefers_env(tmp_path, monkeypatch):
    keys_file = tmp_path / "keys.json"
    set_external_api_key("gemini", "file-key-123", keys_path=keys_file)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert get_api_key("gemini", keys_path=keys_file) == "file-key-123"

    monkeypatch.setenv("GEMINI_API_KEY", "env-key-456")
    assert get_api_key("gemini", keys_path=keys_file) == "env-key-456"


def test_consent_required_for_cloud_only():
    cloud = AppSettings(provider="gemini")
    assert cloud.needs_consent() is True
    cloud.mark_consent_accepted()
    assert cloud.needs_consent() is False

    local = AppSettings(provider="fake")
    assert local.needs_consent() is False


def test_confirmation_never_weakened():
    assert requires_confirmation("send this email to Bob") is not None
    assert requires_confirmation("delete the old files") is not None
    assert requires_confirmation("buy the ticket now") is not None
    assert requires_confirmation("pay the invoice") is not None
    assert requires_confirmation("enter my password") is not None
    assert requires_confirmation("write hello in Notepad") is None


def test_double_esc_detector():
    d = DoubleEscDetector(window_s=1.0)
    assert d.press(10.0) is False
    assert d.press(10.5) is True
    assert d.press(10.7) is False  # resets after firing
    assert d.press(12.0) is False  # too slow (> 1s)


def test_parse_shortcut():
    mods, vk = parse_shortcut("Ctrl+Space")
    assert mods == (MOD_CONTROL | MOD_NOREPEAT)
    assert vk == 0x20

    mods2, vk2 = parse_shortcut("Alt+D")
    assert mods2 == (MOD_ALT | MOD_NOREPEAT)
    assert vk2 == ord("D")


def test_parse_teach_commands():
    text = (
        "Here is how:\n"
        "arrow 10 20 100 120\n"
        "circle 200 200 40\n"
        "box 10 10 50 60\n"
        'point 300 400 "Click here"\n'
        'note 50 60 "Start here"\n'
        "clear\n"
    )
    ops = parse_teach_commands(text)
    assert [o.kind for o in ops] == ["arrow", "circle", "box", "arrow", "note", "clear"]
    assert ops[3].text == "Click here"
    assert ops[4].text == "Start here"


def test_custom_instructions_and_gemini_fake_reply():
    s = AppSettings(
        provider="gemini",
        model="gemini-3.1-flash-lite",
        model_speed="Fastest",
        custom_instructions="Save exports to Reports folder.",
        mode="show_me",
    )
    prompt = build_system_prompt(s)
    assert "Save exports to Reports folder." in prompt
    assert "SHOW ME HOW" in prompt
    assert "NEVER ask to click, type, send, or delete" in prompt

    fake = FakeGeminiLikeProvider('circle 100 200 30\nnote 140 200 "Click Save"')
    res = run_request("show me how to save", s, capture_frame=False, provider_override=fake)
    assert res.ok is True
    assert len(res.draw_ops) == 2
    assert any("Save exports to Reports folder." in m.content for m in fake.seen_messages)

    # Verify Fastest sets lowest-latency thinking config on GeminiProvider
    s_shot = AppSettings(provider="gemini", model="gemini-3.1-flash-lite", model_speed="Fastest", stream_mode="screenshot")
    gp = build_provider(s_shot)
    assert gp.thinking == {"thinkingLevel": "minimal"}


def test_norm_to_screen_clamps():
    assert norm_to_screen(0, 0, 1920, 1080) == (0, 0)
    assert norm_to_screen(1000, 1000, 1920, 1080) == (1919, 1079)
    assert norm_to_screen(500, 500, 1920, 1080) == (960, 540)
    assert norm_to_screen(-50, 1200, 1920, 1080) == (0, 1079)


def test_parse_and_execute_actions_dry_run():
    text = (
        "click 500 500\n"
        'type "hello"\n'
        "press enter\n"
        "scroll 500 500 -240\n"
        "wait 100\n"
        'say "Working..."\n'
        'done "All set"\n'
    )
    ops = parse_action_commands(text)
    assert [o.kind for o in ops] == ["click", "type", "press", "scroll", "wait", "say", "done"]

    seen_cursor = []
    seen_says = []
    count, msg, saw_done = execute_actions(
        ops,
        screen_w=1920,
        screen_h=1080,
        action_delay_s=0.0,
        is_stopped=lambda: False,
        on_cursor=lambda x, y, k: seen_cursor.append((x, y, k)),
        on_say=seen_says.append,
        dry_run=True,
    )
    assert count == 4
    assert saw_done is True
    assert msg == "All set"
    assert seen_cursor[0] == (960, 540, "click")
    assert seen_says == ["Working...", "All set"]


def test_live_reply_chunks_merge_without_repeating_overlap():
    from freefall.my_skydive.live_session import _normalize_reply_key

    assert _append_stream_text("Opening the app", "Opening the app") == "Opening the app"
    assert _append_stream_text("Opening", "Opening the app.") == "Opening the app."
    assert _append_stream_text("Please open", "open the app.") == "Please open the app."
    assert _normalize_reply_key("Done!") == _normalize_reply_key("  done. ")
    assert _normalize_reply_key("Opened YouTube.") == "opened youtube"


def test_dangerous_combo_respects_confirmation():
    ops = parse_action_commands("press shift+delete")
    count, msg, _ = execute_actions(
        ops,
        screen_w=1920,
        screen_h=1080,
        action_delay_s=0.0,
        is_stopped=lambda: False,
        confirm_fn=lambda _prompt: False,
        dry_run=True,
    )
    assert count == 0
    assert "Cancelled" in msg


def test_stop_cancels_click_during_preview(monkeypatch):
    import freefall.my_skydive.executor as executor

    stopped = False
    clicks = []
    returned = []

    def stop_during_preview(_seconds):
        nonlocal stopped
        stopped = True

    monkeypatch.setattr(executor, "CLICK_PREVIEW_SECONDS", 1.0)
    monkeypatch.setattr(executor.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(executor.time, "sleep", stop_during_preview)
    monkeypatch.setattr(executor, "_win32_click", lambda *args, **kwargs: clicks.append((args, kwargs)))

    count, msg, _ = executor.execute_actions(
        [executor.ActionOp(kind="click", x=500, y=500)],
        screen_w=1920,
        screen_h=1080,
        action_delay_s=0.0,
        is_stopped=lambda: stopped,
        on_cursor=lambda *_args: None,
        on_cursor_return=lambda: returned.append(True),
        dry_run=False,
    )

    assert count == 0
    assert "before click" in msg
    assert clicks == []
    assert returned == [True]


def test_click_returns_cursor_after_action(monkeypatch):
    import freefall.my_skydive.executor as executor

    returned = []
    monkeypatch.setattr(executor, "CLICK_PREVIEW_SECONDS", 0.0)
    count, _msg, _ = executor.execute_actions(
        [executor.ActionOp(kind="click", x=500, y=500)],
        screen_w=1920,
        screen_h=1080,
        action_delay_s=0.0,
        is_stopped=lambda: False,
        on_cursor=lambda *_args: None,
        on_cursor_return=lambda: returned.append(True),
        dry_run=False,
    )
    assert count == 1
    assert returned == [True]


def test_win32_input_struct_size():
    import ctypes
    import sys
    from freefall.my_skydive.executor import _INPUT

    if sys.platform == "win32" and ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(_INPUT) == 40


def test_parse_action_variants():
    text = "- click 500, 400\n1. type 'hello world'\n* done \"ok\""
    ops = parse_action_commands(text)
    assert [o.kind for o in ops] == ["click", "type", "done"]
    assert (ops[0].x, ops[0].y) == (500.0, 400.0)
    assert ops[1].text == "hello world"


def test_wav_peak_level_detects_silence():
    import io
    import struct
    import wave
    from freefall.my_skydive.voice import SILENCE_PEAK_THRESHOLD, transcribe_with_gemini, wav_peak_level

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(struct.pack("<10h", *([0] * 10)))
    silent_wav = buf.getvalue()
    assert wav_peak_level(silent_wav) < SILENCE_PEAK_THRESHOLD
    # Must return empty immediately without calling Gemini
    assert transcribe_with_gemini(silent_wav, "fake-key") == ""


def test_live_tools_respect_mode_and_safety():
    from freefall.my_skydive.live_session import RealTimeLiveSession, build_live_tools

    show_names = {t.name for t in build_live_tools("show_me")}
    assert show_names == {"draw_mark", "draw_sketch", "draw_path", "clear_marks", "remember_fact", "forget_fact", "show_numbers", "hide_numbers"}

    do_names = {t.name for t in build_live_tools("do_it")}
    assert {
        "click_at", "type_text", "press_key", "scroll_screen",
        "draw_mark", "clear_marks", "show_numbers", "hide_numbers",
        "click_number", "browser_tab", "arrange_side_by_side", "run_routine",
    }.issubset(do_names)
    assert "open_app" not in do_names

    # Hard code-level block: show_me mode refuses open_app / click_at / type_text
    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    res = sess._execute_tool_call("open_app", {"name": "notepad"})
    assert res["ok"] is False
    assert "draw-only" in res["error"]


def test_user_profile_persists_and_injects_into_prompt(tmp_path):
    from freefall.my_skydive.runner import build_profile_block

    p = tmp_path / "settings.json"
    s = AppSettings(
        user_name="Thongam David",
        user_role="Designer",
        user_bio="Uses Chrome profile Thongam David. Prefers concise English replies.",
    )
    save_settings(s, path=p)
    loaded = load_settings(path=p)
    assert loaded.user_name == "Thongam David"
    assert loaded.user_role == "Designer"
    assert "Thongam David" in loaded.user_bio

    block = build_profile_block(loaded)
    assert "Name: Thongam David" in block
    prompt = build_system_prompt(loaded)
    assert "Name: Thongam David" in prompt


def test_persistent_memory_store_and_secret_block(tmp_path):
    from freefall.my_skydive.memory import add_memory, build_memories_block, load_memories, remove_memory

    mp = tmp_path / "memories.json"
    ok, _msg, item = add_memory("User name is Thongam David", category="name", path=mp)
    assert ok is True and item is not None

    # Deduplication
    ok2, msg2, _ = add_memory("user name is thongam david", category="name", path=mp)
    assert ok2 is True and "Already" in msg2
    assert len(load_memories(mp)) == 1

    # Safety: refuse passwords / API keys
    ok_sec, msg_sec, _ = add_memory("My password is supersecret", category="general", path=mp)
    assert ok_sec is False and "safety" in msg_sec.lower()
    assert len(load_memories(mp)) == 1

    block = build_memories_block(mp)
    assert "Thongam David" in block

    removed = remove_memory(query="thongam", path=mp)
    assert removed == 1
    assert load_memories(mp) == []


def test_window_search_and_jiwa_tools():
    from freefall.my_skydive.live_session import RealTimeLiveSession, build_live_tools
    from freefall.my_skydive.window_tools import build_search_url

    assert build_search_url("youtube", "lofi beats") == "https://www.youtube.com/results?search_query=lofi+beats"
    assert "&sp=EgIQAg%253D%253D" in (build_search_url("youtube", "mkbhd", channel=True) or "")
    assert build_search_url("google", "weather imphal") == "https://www.google.com/search?q=weather+imphal"
    assert build_search_url("unknown", "test") is None
    assert build_search_url("google", "   ") is None

    do_names = {t.name for t in build_live_tools("do_it")}
    assert {"manage_window", "save_screenshot", "task_progress"}.issubset(do_names)
    assert "web_search" not in do_names

    show_names = {t.name for t in build_live_tools("show_me")}
    assert "manage_window" not in show_names
    assert "web_search" not in show_names

    # Hard guard: show_me refuses manage_window
    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    res = sess._execute_tool_call("manage_window", {"action": "minimize", "target": "active"})
    assert res["ok"] is False and "draw_only" in res["error"].replace("draw-only", "draw_only")


def test_desktop_shortcut_finds_onedrive_copy_suffix(tmp_path):
    from freefall.my_skydive.shortcuts import (
        find_desktop_shortcut as _find_desktop_shortcut,
        score_shortcut_match as _score_shortcut_match,
    )

    assert _score_shortcut_match("YouTube (1)", "youtube") > _score_shortcut_match("YouTube Music", "youtube")
    assert _score_shortcut_match("YouTube", "youtube") == 100

    desktop = tmp_path / "OneDrive" / "Desktop"
    start_menu = tmp_path / "StartMenu"
    desktop.mkdir(parents=True)
    start_menu.mkdir(parents=True)
    yt_copy = desktop / "YouTube (1).lnk"
    yt_music = desktop / "YouTube Music.lnk"
    yt_start = start_menu / "YouTube.lnk"
    yt_copy.write_bytes(b"")
    yt_music.write_bytes(b"")
    yt_start.write_bytes(b"")

    found = _find_desktop_shortcut("youtube", desktop_dirs=[desktop], start_menu_dirs=[start_menu])
    assert found == str(yt_copy)


def test_number_labels_store_and_safety():
    from freefall.my_skydive.labels import NumberLabelStore
    from freefall.my_skydive.live_session import RealTimeLiveSession

    store = NumberLabelStore()
    targets = store.set_targets([
        {"name": "Search", "x": 500, "y": 120, "type": "Edit"},
        {"name": "Sign in", "x": 920, "y": 60, "type": "Button"},
    ])
    assert len(targets) == 2
    assert store.get(1).name == "Search"
    assert store.get(2).x == 920.0
    assert store.get(99) is None
    store.clear()
    assert store.all() == []

    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    assert sess._execute_tool_call("click_number", {"number": 1})["ok"] is False
    assert sess._execute_tool_call("browser_tab", {"action": "new_tab"})["ok"] is False
    assert sess._execute_tool_call("arrange_side_by_side", {"left_app": "chrome", "right_app": "notepad"})["ok"] is False


def test_browser_tabs_smart_paste_double_space_and_hinglish(tmp_path):
    from freefall.my_skydive.executor import should_smart_paste
    from freefall.my_skydive.hinglish import normalize_hinglish_command
    from freefall.my_skydive.hotkeys import DoubleSpaceDetector
    from freefall.my_skydive.window_tools import browser_tab_combo

    assert browser_tab_combo("new_tab")[0] == "ctrl+t"
    assert browser_tab_combo("next_tab")[0] == "ctrl+tab"
    assert browser_tab_combo("previous_tab")[0] == "ctrl+shift+tab"
    assert browser_tab_combo("close_tab")[0] == "ctrl+w"
    assert browser_tab_combo("reopen_tab")[0] == "ctrl+shift+t"
    assert browser_tab_combo("invalid") is None

    assert should_smart_paste("hello") is False
    assert should_smart_paste("this is a much longer sentence that should use clipboard paste") is True
    assert should_smart_paste("namaste 🙏") is True

    ds = DoubleSpaceDetector(gap_s=0.38, quiet_s=0.25)
    assert ds.press(now=1.0) is False
    assert ds.press(now=1.2) is True
    ds.note_other_key(now=2.0)
    assert ds.press(now=2.1) is False  # right after typing a letter -> ignored

    assert normalize_hinglish_command("youtube kholo") == "open youtube"
    assert normalize_hinglish_command("neeche scroll karo") == "scroll down"
    assert normalize_hinglish_command("tab band kar do") == "close current tab"
    assert normalize_hinglish_command("5 par click karo") == "click 5"
    assert normalize_hinglish_command("chrome left aur notepad right laga do") == "put chrome and notepad side by side"
    assert normalize_hinglish_command("Open Calculator please") == "Open Calculator please"

    # Settings persistence for new mic & wake fields
    p = tmp_path / "settings.json"
    save_settings(AppSettings(mic_device="USB Mic", wake_word_enabled=True, double_space_wake=True), path=p)
    loaded = load_settings(path=p)
    assert loaded.mic_device == "USB Mic"
    assert loaded.wake_word_enabled is True
    assert loaded.double_space_wake is True


def test_privacy_browser_check_mic_cleanup_logger_and_routines(tmp_path):
    from freefall.my_skydive.live_session import RealTimeLiveSession
    from freefall.my_skydive.logger import log_error
    from freefall.my_skydive.routines import add_routine, find_routine, load_routines, remove_routine
    from freefall.my_skydive.runner import capture_screen_jpeg
    from freefall.my_skydive.voice import clean_device_name, filter_and_dedupe_devices
    from freefall.my_skydive.window_tools import is_browser_title

    # Default stream mode is now 'live' to match Start My Skydive
    assert AppSettings().stream_mode == "live"

    # Privacy guarantee: private_app that isn't open MUST refuse full-screen capture
    try:
        capture_screen_jpeg(private_app="__definitely_nonexistent_app_12345__")
        assert False, "Expected RuntimeError when private_app window is missing"
    except RuntimeError as exc:
        assert "refusing full-screen" in str(exc).lower()

    # Browser tab title detection
    assert is_browser_title("YouTube - Google Chrome") is True
    assert is_browser_title("Untitled - Notepad") is False
    assert is_browser_title("Docs - Microsoft Edge") is True

    # Mic cleanup & dedupe
    raw_mics = [
        (0, "Microsoft Sound Mapper - Input"),
        (1, "Microphone Array (Realtek(R) Au"),
        (6, "Microphone Array (Realtek(R) Audio)"),
        (17, "PC Speaker (Realtek HD Audio output)"),
        (18, "Stereo Mix (Realtek HD Audio Stereo input)"),
        (24, "Headset (@System32\\drivers\\bthhfenum.sys,#2;%1 Hands-Free%0\r\n;(TWS))"),
    ]
    cleaned = filter_and_dedupe_devices(raw_mics)
    names = [n for _i, n in cleaned]
    assert "Microphone Array (Realtek(R) Audio)" in names
    assert "Microphone Array (Realtek(R) Au" not in names
    assert not any("sound mapper" in n.lower() or "pc speaker" in n.lower() or "stereo mix" in n.lower() for n in names)
    assert "\r" not in clean_device_name(raw_mics[-1][1])

    # Logger scrubs API keys before writing to disk
    lp = tmp_path / "test.log"
    fake_tok = "AQ." + "TESTDUMMYKEY1234567890"
    log_error("unit_test", f"failed with key {fake_tok}", path=lp)
    content = lp.read_text(encoding="utf-8")
    assert fake_tok not in content
    assert "[REDACTED_KEY]" in content

    # Quick routines CRUD + show_me guard
    rp = tmp_path / "routines.json"
    ok, _msg = add_routine("Coding mode", ["vscode", "chrome"], side_by_side=True, path=rp)
    assert ok is True
    assert find_routine("coding", path=rp).apps == ["vscode", "chrome"]
    assert remove_routine("Coding mode", path=rp) is True
    assert find_routine("coding", path=rp) is None
    assert len(load_routines(rp)) == 2  # defaults preserved

    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    assert sess._execute_tool_call("run_routine", {"name": "Study mode"})["ok"] is False


def test_click_accuracy_region_mapping_and_uia_target_cleanup():
    from freefall.my_skydive.executor import norm_to_screen
    from freefall.my_skydive.uia_helper import clean_uia_target

    # Multi-monitor / private_app region offset mapping
    sx, sy = norm_to_screen(500, 500, 1920, 1080, origin_x=1920, origin_y=0)
    assert sx == 1920 + 960
    assert sy == 540

    sx0, sy0 = norm_to_screen(0, 0, 800, 600, origin_x=100, origin_y=200)
    assert (sx0, sy0) == (100, 200)

    # Filler-word stripping so UIA matches more buttons
    assert clean_uia_target("the Search button") == "Search"
    assert clean_uia_target("Click on Sign in link") == "Sign in"
    assert clean_uia_target("Address bar") == "Address"
    assert clean_uia_target("Back") == "Back"


def test_multistep_wait_for_ui_tool_and_safety():
    from freefall.my_skydive.live_session import RealTimeLiveSession, build_live_tools

    assert "wait_for_ui" in {t.name for t in build_live_tools("do_it")}
    assert "task_progress" in {t.name for t in build_live_tools("do_it")}
    assert "wait_for_ui" not in {t.name for t in build_live_tools("show_me")}

    # Blocked in show_me mode
    sess_show = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    assert sess_show._execute_tool_call("wait_for_ui", {"seconds": 0.2})["ok"] is False

    # Allowed and clamped in do_it mode
    sess_do = RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    res = sess_do._execute_tool_call("wait_for_ui", {"seconds": 0.2})
    assert res["ok"] is True
    assert "0.2s" in res["result"]


def test_task_progress_notifies_ui_and_validates(monkeypatch):
    from types import SimpleNamespace
    from freefall.my_skydive import live_session
    from freefall.my_skydive.live_session import RealTimeLiveSession

    updates = []
    sess = RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        on_task_progress=updates.append,
        api_key="test",
    )
    result = sess._execute_tool_call("task_progress", {
        "tasks": ["Open browser", "Search YouTube"],
        "completed": [0],
        "active": 1,
        "state": "running",
    })
    assert result["ok"] is True
    assert updates[0]["completed"] == [0]
    assert updates[0]["active"] == 1
    bad = sess._execute_tool_call("task_progress", {"tasks": [], "completed": [], "active": -1, "state": "done"})
    assert bad["ok"] is False

    # A saved routine returns a plan; app launches still happen through Start search.
    monkeypatch.setattr(live_session, "find_routine", lambda _name: SimpleNamespace(
        name="Study mode", apps=["Notepad", "Chrome"], side_by_side=True
    ))
    routine = sess._execute_tool_call("run_routine", {"name": "Study mode"})
    assert routine["apps"] == ["Notepad", "Chrome"]
    assert routine["side_by_side"] is True
    assert "through Start search" in routine["result"]


def test_labeled_box_mark_centers_on_resolved_target(monkeypatch):
    from freefall.my_skydive import live_session

    monkeypatch.setattr(live_session, "find_element_center", lambda *a, **kw: (750.0, 520.0, "YouTube (1)"))
    drawn = []
    sess = live_session.RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        on_draw=drawn.extend,
        api_key="test",
    )
    res = sess._execute_tool_call("draw_mark", {
        "kind": "box", "x": 500, "y": 400, "w": 50, "h": 30, "label": "YouTube"
    })
    assert res["ok"] is True
    assert drawn[0].args == (725.0, 505.0, 50.0, 30.0)


def test_open_start_menu_win_key_fallback(monkeypatch):
    from freefall.my_skydive import live_session

    captured = []
    monkeypatch.setattr(live_session, "find_element_center", lambda *a, **kw: None)
    monkeypatch.setattr(
        live_session,
        "execute_actions",
        lambda ops, **_kw: (captured.extend(ops) or 1, "Ran press (1 step).", False),
    )
    monkeypatch.setattr(live_session.time, "sleep", lambda _s: None)
    sess = live_session.RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    res = sess._execute_tool_call("open_start_menu", {})
    assert res["ok"] is True
    assert captured[0].kind == "press"
    assert captured[0].text == "win"


def test_click_speed_sound_cues_and_smart_media_pause(monkeypatch):
    from freefall.my_skydive import system_controls
    from freefall.my_skydive.sounds import play_cue

    s = AppSettings(click_speed="Fast", sound_cues=False).normalized()
    assert s.click_preview_s() == 0.15
    assert AppSettings(click_speed="Normal").click_preview_s() == 0.4
    assert AppSettings(click_speed="Safe").click_preview_s() == 0.7
    assert AppSettings(click_speed="invalid").normalized().click_speed == "Normal"
    play_cue("start", enabled=False)  # must be safe silent no-op

    taps = []
    monkeypatch.setattr(system_controls, "_run_ps", lambda _s, timeout_s=6.0: (True, "Playing"))
    assert system_controls._get_media_playback_state() == "Playing"

    monkeypatch.setattr(system_controls, "_tap_media_key", lambda vk, n=1: taps.append(vk))
    monkeypatch.setattr(system_controls, "_get_media_playback_state", lambda: "Paused")
    ok, msg = system_controls.media_control("pause")
    assert ok is True and "Already paused" in msg and taps == []

    monkeypatch.setattr(system_controls, "_get_media_playback_state", lambda: "Playing")
    ok2, msg2 = system_controls.media_control("play")
    assert ok2 is True and "Already playing" in msg2 and taps == []

    ok3, msg3 = system_controls.media_control("pause")
    assert ok3 is True and "Paused" in msg3 and len(taps) == 1


def test_open_exact_app_strict_matching_and_fallback(monkeypatch, tmp_path):
    from freefall.my_skydive import live_session
    from freefall.my_skydive.shortcuts import find_exact_app_shortcut

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "YouTube (1).lnk").write_bytes(b"lnk")
    (desktop / "YouTube Music.lnk").write_bytes(b"lnk")

    assert find_exact_app_shortcut("youtube", desktop_dirs=[desktop], start_menu_dirs=[]) == str(desktop / "YouTube (1).lnk")
    # Never fuzzy-match an unrelated or longer app name!
    assert find_exact_app_shortcut("you", desktop_dirs=[desktop], start_menu_dirs=[]) is None
    assert find_exact_app_shortcut("totally-fake-app-xyz", desktop_dirs=[desktop], start_menu_dirs=[]) is None

    # Already-open window focuses immediately without touching shortcuts.
    monkeypatch.setattr(live_session, "focus_exact_window", lambda name: (True, "YouTube") if name == "YouTube" else (False, ""))
    monkeypatch.setattr(live_session, "find_exact_app_shortcut", lambda _n: None)
    monkeypatch.setattr(live_session.time, "sleep", lambda _s: None)
    sess = live_session.RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    ok_res = sess._execute_tool_call("open_exact_app", {"name": "YouTube"})
    assert ok_res["ok"] is True and ok_res["method"] == "focused_existing" and ok_res["active_window"] == "YouTube"

    miss_res = sess._execute_tool_call("open_exact_app", {"name": "UnknownApp123"})
    assert miss_res["ok"] is False and miss_res["fallback"] == "start_menu"
    assert AppSettings().click_speed == "Normal"


def test_hidden_mark_ids_stay_stable_on_refresh():
    from freefall.my_skydive.som import HiddenMarkStore

    store = HiddenMarkStore()
    first = store.replace([
        {"name": "Home", "x": 50, "y": 100, "type": "Button"},
        {"name": "Search", "x": 500, "y": 60, "type": "Edit"},
        {"name": "Play", "x": 300, "y": 400, "type": "Button"},
    ])
    search_id = next(m.mark_id for m in first if m.name == "Search")
    play_id = next(m.mark_id for m in first if m.name == "Play")

    # Insert a brand-new item at the top — existing IDs must NOT shift!
    second = store.replace([
        {"name": "New Banner", "x": 500, "y": 20, "type": "Button"},
        {"name": "Home", "x": 51, "y": 100, "type": "Button"},
        {"name": "Search", "x": 501, "y": 61, "type": "Edit"},
        {"name": "Play", "x": 300, "y": 400, "type": "Button"},
    ])
    assert store.get(search_id).name == "Search"
    assert store.get(play_id).name == "Play"
    new_banner_id = next(m.mark_id for m in second if m.name == "New Banner")
    assert new_banner_id not in (search_id, play_id)


def test_voice_name_setting_and_gemini_live_speech_config():
    from freefall.providers.gemini_live import LiveSessionConfig, build_setup_message

    assert AppSettings().voice_name == "Aoede"
    assert AppSettings(voice_name="Kore").normalized().voice_name == "Kore"
    assert AppSettings(voice_name="InvalidVoice").normalized().voice_name == "Aoede"

    cfg = LiveSessionConfig(voice_name="Zephyr")
    msg = build_setup_message("gemini-4-live", cfg)
    assert msg["setup"]["generationConfig"]["speechConfig"] == {
        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Zephyr"}}
    }


def test_pc_tools_and_voice_preview_safety(monkeypatch, tmp_path):
    from freefall.my_skydive import pc_tools
    from freefall.my_skydive.live_session import build_live_tools
    from freefall.my_skydive.voice_preview import preview_voice_async

    do_names = {t.name for t in build_live_tools("do_it")}
    assert {
        "set_dark_mode", "open_file_or_folder", "pc_power_action",
        "video_player_control", "read_selected_text",
    }.issubset(do_names)

    # File finder finds exact matching file
    docs = tmp_path / "Docs"
    docs.mkdir()
    resume = docs / "David_Resume_2026.pdf"
    resume.write_bytes(b"pdf")
    assert pc_tools.find_file_or_folder("resume", search_dirs=[docs]) == resume
    assert pc_tools.find_file_or_folder("missing-xyz", search_dirs=[docs]) is None

    # Destructive actions respect confirmation refusal
    ok_bin, msg_bin = pc_tools.pc_power_action("empty_recycle_bin", confirm_fn=lambda _q: False)
    assert ok_bin is False and "Cancelled" in msg_bin
    ok_slp, msg_slp = pc_tools.pc_power_action("sleep", confirm_fn=lambda _q: False)
    assert ok_slp is False and "Cancelled" in msg_slp

    # Video player shortcuts fire expected keys
    pressed = []
    monkeypatch.setattr(pc_tools, "_win32_press_combo", lambda k: pressed.append(k))
    monkeypatch.setattr(pc_tools.time, "sleep", lambda _s: None)
    assert pc_tools.video_player_control("forward_30")[0] is True
    assert pressed == ["l", "l", "l"]

    # Voice preview safely reports missing key without crashing
    done_args = []
    monkeypatch.setattr("freefall.my_skydive.voice_preview.get_api_key", lambda _p: "")
    preview_voice_async("Aoede", on_done=lambda ok, m: done_args.append((ok, m)))
    assert done_args and done_args[0][0] is False


def test_jiwa_click_engine_mode_and_invoke(monkeypatch):
    from freefall.my_skydive import live_session

    assert AppSettings(stream_mode="jiwa").normalized().stream_mode == "jiwa"
    cursors = []
    monkeypatch.setattr(live_session, "invoke_element", lambda q, **_kw: (True, 500.0, 200.0, q))
    monkeypatch.setattr(live_session.time, "sleep", lambda _s: None)
    sess = live_session.RealTimeLiveSession(
        AppSettings(mode="do_it", stream_mode="jiwa"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        on_cursor=lambda x, y, k: cursors.append((x, y, k)),
        api_key="test",
    )
    res = sess._execute_tool_call("click_at", {"x": 500, "y": 200, "target": "Search"})
    assert res["ok"] is True and res["click_method"] == "jiwa_invoke"
    assert "Invoked 'Search'" in res["result"]
    assert len(cursors) == 1

    # Pure Jiwa fallback: when InvokePattern/UIA misses, click directly at (x, y) — NO hidden marks or zoom refine!
    monkeypatch.setattr(live_session, "invoke_element", lambda *_a, **_kw: None)
    monkeypatch.setattr(live_session, "execute_actions", lambda ops, **_kw: (1, "Ran click (1 step).", False))
    monkeypatch.setattr(live_session, "refine_click_with_zoom", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("zoom_refine must NOT run in jiwa mode")))
    res_direct = sess._execute_tool_call("click_at", {"x": 420, "y": 310, "target": "Play"})
    assert res_direct["ok"] is True and res_direct["click_method"] == "jiwa_direct"

def test_volume_and_brightness_controls_and_safety():
    from freefall.my_skydive.live_session import RealTimeLiveSession, build_live_tools
    from freefall.my_skydive.system_controls import clamp_percent, resolve_step_delta

    assert clamp_percent(-10) == 0
    assert clamp_percent(140) == 100
    assert clamp_percent(30.4) == 30
    assert resolve_step_delta("little") == 8
    assert resolve_step_delta("medium") == 16
    assert resolve_step_delta("lot") == 30

    do_names = {t.name for t in build_live_tools("do_it")}
    show_names = {t.name for t in build_live_tools("show_me")}
    assert {"set_volume", "set_brightness"}.issubset(do_names)
    assert "set_volume" not in show_names
    assert "set_brightness" not in show_names

    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    assert sess._execute_tool_call("set_volume", {"action": "set", "percent": 30})["ok"] is False
    assert sess._execute_tool_call("set_brightness", {"action": "down", "amount": "little"})["ok"] is False


def test_media_sysinfo_history_timers_updater_and_safety(tmp_path):
    from freefall.my_skydive.autostart import default_launch_command
    from freefall.my_skydive.history import clear_history, load_history, record_action
    from freefall.my_skydive.live_session import RealTimeLiveSession, build_live_tools
    from freefall.my_skydive.system_controls import get_system_info
    from freefall.my_skydive.timers import TimerManager, _format_duration
    from freefall.my_skydive.updater import is_newer_version

    # Tool exposure & show_me safety guard
    do_names = {t.name for t in build_live_tools("do_it")}
    show_names = {t.name for t in build_live_tools("show_me")}
    new_tools = {
        "media_control", "system_info", "quick_setting",
        "read_clipboard", "copy_to_clipboard", "set_timer", "cancel_timers",
    }
    assert new_tools.issubset(do_names)
    assert show_names.isdisjoint(new_tools)

    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    for t in new_tools:
        assert sess._execute_tool_call(t, {})["ok"] is False

    # Native system info (battery & time)
    ok, msg = get_system_info("all")
    assert ok is True and "Current time:" in msg

    # History logging & secret scrubbing
    hp = tmp_path / "history.json"
    fake_tok = "AQ." + "TESTSECRET1234567890"
    record_action("open_app", f"Opened Notepad {fake_tok}", ok=True, path=hp)
    loaded = load_history(hp)
    assert len(loaded) == 1
    assert fake_tok not in loaded[0].summary
    assert "[REDACTED_KEY]" in loaded[0].summary
    clear_history(hp)
    assert load_history(hp) == []

    # Timers
    tm = TimerManager()
    assert _format_duration(45) == "45s"
    assert _format_duration(300) == "5m"
    ok_t, msg_t = tm.schedule(60, "Tea break")
    assert ok_t is True and "1m" in msg_t
    assert tm.active_count() == 1
    assert tm.cancel_all() == 1

    # Updater semver compare & autostart command
    assert is_newer_version("v0.2.0", "0.1.0") is True
    assert is_newer_version("v0.1.0", "0.1.0") is False
    assert is_newer_version("0.0.9", "0.1.0") is False
    assert "Skydive" in default_launch_command() or "python" in default_launch_command().lower()


def test_zoom_refine_crop_parse_and_screen_change():
    from PIL import Image
    from freefall.my_skydive.zoom_refine import (
        compute_crop_box,
        compute_screen_change,
        parse_refine_response,
    )

    # Crop box clamps cleanly near edges and on secondary monitors
    assert compute_crop_box(10, 10, 1920, 1080, crop_size=320) == (0, 0, 320, 320)
    assert compute_crop_box(1915, 1075, 1920, 1080, crop_size=320) == (1600, 760, 320, 320)
    assert compute_crop_box(2000, 500, 1920, 1080, crop_size=320, origin_x=1920, origin_y=0) == (1920, 340, 320, 320)

    # Safe JSON parsing & bounds clamping
    assert parse_refine_response('{"found": true, "x": 152, "y": 168}', 320, 320) == (152, 168)
    assert parse_refine_response('```json\n{"found": true, "x": 999, "y": -5}\n```', 320, 320) == (319, 0)
    assert parse_refine_response('{"found": false}', 320, 320) is None
    assert parse_refine_response("not json", 320, 320) is None

    # Fast post-action visual diff check
    img_a = Image.new("L", (160, 90), 20)
    img_b = Image.new("L", (160, 90), 20)
    changed_same, delta_same = compute_screen_change(img_a, img_b)
    assert changed_same is False and delta_same == 0.0

    img_c = Image.new("L", (160, 90), 90)
    changed_diff, delta_diff = compute_screen_change(img_a, img_c)
    assert changed_diff is True and delta_diff > 10.0


def test_click_at_asks_instead_of_guessing_when_unconfirmed(monkeypatch):
    from freefall.my_skydive import live_session

    monkeypatch.setattr(live_session, "find_element_center", lambda *a, **kw: None)
    monkeypatch.setattr(live_session, "refine_click_with_zoom", lambda gx, gy, *a, **kw: (gx, gy, False))

    sess = live_session.RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="fake-key",
    )
    res = sess._execute_tool_call("click_at", {"x": 500, "y": 500, "target": "mystery tiny icon"})
    assert res["ok"] is False
    assert res["needs_user_help"] is True
    assert res["click_method"] == "unsure"


def test_uia_timeout_helper():
    import io
    import time
    from freefall.my_skydive.uia_helper import _readline_with_timeout

    class _FastProc:
        stdout = io.StringIO('{"ok":true}\n')

    assert _readline_with_timeout(_FastProc(), timeout_s=0.5) == '{"ok":true}\n'

    class _SlowStream:
        def readline(self):
            time.sleep(1.0)
            return '{"ok":false}\n'

    class _SlowProc:
        stdout = _SlowStream()

    t0 = time.perf_counter()
    assert _readline_with_timeout(_SlowProc(), timeout_s=0.15) is None
    assert (time.perf_counter() - t0) < 0.6


def test_draw_path_live_strokes():
    from freefall.my_skydive.live_session import RealTimeLiveSession

    drawn_ops = []
    sess = RealTimeLiveSession(
        AppSettings(mode="show_me"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        on_draw=lambda ops: drawn_ops.extend(ops),
        api_key="test",
    )
    res = sess._execute_tool_call("draw_path", {
        "strokes": [
            [[400, 300], [600, 300], [600, 500], [400, 500], [400, 300]],
            [[450, 380], [450, 390]],
            [[550, 380], [550, 390]],
        ],
        "color": "#34D399",
        "width": 5,
        "label": "Smiley",
    })
    assert res["ok"] is True
    assert len(drawn_ops) == 1
    assert drawn_ops[0].kind == "stroke"
    assert drawn_ops[0].color == "#34D399"
    assert drawn_ops[0].width == 5
    assert len(drawn_ops[0].args) == 3


def test_hand_drawn_sketches_library():
    from freefall.my_skydive.sketches import AVAILABLE_SKETCHES, build_sketch

    for name in AVAILABLE_SKETCHES:
        strokes = build_sketch(name, cx=500, cy=500, size=130)
        assert strokes is not None and len(strokes) >= 1
        for st in strokes:
            assert len(st) >= 2
            for x, y in st:
                assert 20.0 <= x <= 980.0 and 20.0 <= y <= 980.0

    assert len(build_sketch("smiley face")) == 6
    assert len(build_sketch("ice cream")) == 10
    assert build_sketch("nonexistent_thing_xyz") is None


def test_hidden_som_ambiguity_mouse_nearest_and_retry_guard():
    import io
    from PIL import Image
    from freefall.my_skydive.live_session import RealTimeLiveSession
    from freefall.my_skydive.retry_guard import RetryTracker, is_never_retry_action
    from freefall.my_skydive.som import (
        HiddenMarkStore,
        annotate_frame_with_marks,
        describe_screen_position,
        find_matching_marks,
        format_ambiguous_question,
    )
    from freefall.providers.base import Frame

    # Hidden Set-of-Mark store + off-screen annotation copy (original untouched!)
    store = HiddenMarkStore()
    marks = store.replace([
        {"name": "Save", "x": 120, "y": 100, "type": "Button"},
        {"name": "Save", "x": 850, "y": 900, "type": "Button"},
        {"name": "Open", "x": 500, "y": 500, "type": "Button"},
    ])
    assert len(marks) == 3
    assert store.nearest(490, 510).name == "Open"

    base_img = Image.new("RGB", (640, 360), (20, 20, 24))
    buf = io.BytesIO()
    base_img.save(buf, format="JPEG", quality=85)
    orig_frame = Frame(jpeg=buf.getvalue(), width=640, height=360, t=0.0)
    marked_frame = annotate_frame_with_marks(orig_frame, marks)
    assert marked_frame.jpeg != orig_frame.jpeg  # copy has hidden badges
    assert (marked_frame.width, marked_frame.height) == (640, 360)

    # Ambiguity detection asks in plain words (NEVER mentions mark numbers!)
    dupes = find_matching_marks("Save", marks)
    assert len(dupes) == 2
    assert describe_screen_position(120, 100) == "top-left"
    assert describe_screen_position(850, 900) == "bottom-right"
    q = format_ambiguous_question("Save", dupes)
    assert "top-left" in q and "bottom-right" in q
    assert "1" not in q and "2" in q  # count is fine; mark IDs are not listed

    sess = RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    sess._hidden_marks = store
    amb_res = sess._execute_tool_call("click_at", {"x": 120, "y": 100, "target": "Save"})
    assert amb_res["ok"] is False and amb_res["ambiguous"] is True and amb_res["needs_user_help"] is True

    # Retry guard: max 2 retries, NEVER retry send / delete / payment!
    assert is_never_retry_action("click_at", {"target": "Send email"}) is True
    assert is_never_retry_action("click_at", {"target": "Delete file"}) is True
    assert is_never_retry_action("click_at", {"target": "Pay now"}) is True
    assert is_never_retry_action("press_key", {"combo": "shift+delete"}) is True
    assert is_never_retry_action("click_at", {"target": "Open folder"}) is False

    rt = RetryTracker(max_retries=2)
    r_pay = rt.record_outcome("k1", "click_at", {"target": "Pay now"}, False)
    assert r_pay["can_retry"] is False and r_pay["stop_and_tell_user"] is True

    r1 = rt.record_outcome("k2", "click_at", {"target": "Open"}, False)
    r2 = rt.record_outcome("k2", "click_at", {"target": "Open"}, False)
    r3 = rt.record_outcome("k2", "click_at", {"target": "Open"}, False)
    assert r1["can_retry"] is True and r2["can_retry"] is True
    assert r3["can_retry"] is False and r3["stop_and_tell_user"] is True


def test_task_progress_blocks_premature_done_and_tracks_remaining():
    from freefall.my_skydive.live_session import RealTimeLiveSession
    from freefall.my_skydive.settings import AppSettings

    sess = RealTimeLiveSession(
        AppSettings(mode="do_it"),
        on_status=lambda _s: None,
        on_reply=lambda _r: None,
        on_error=lambda _e: None,
        api_key="test",
    )
    tasks = ["Open YouTube", "Search for Closer", "Play the song"]
    r_run = sess._execute_tool_call("task_progress", {
        "tasks": tasks,
        "completed": [0],
        "active": 1,
        "state": "running",
    })
    assert r_run["ok"] is True
    assert r_run["remaining_steps"] == ["Search for Closer", "Play the song"]

    # Attempting to mark done while step 2 & 3 remain MUST be rejected
    r_bad = sess._execute_tool_call("task_progress", {
        "tasks": tasks,
        "completed": [0],
        "active": -1,
        "state": "done",
    })
    assert r_bad["ok"] is False
    assert r_bad["cannot_finish_yet"] is True
    assert r_bad["remaining_steps"] == ["Search for Closer", "Play the song"]

    # Once every step is completed, state="done" succeeds and clears state
    r_done = sess._execute_tool_call("task_progress", {
        "tasks": tasks,
        "completed": [0, 1, 2],
        "active": -1,
        "state": "done",
    })
    assert r_done["ok"] is True
    assert sess._task_items == []
    assert sess._task_active is False


def test_uia_worker_uses_reentrant_lock():
    import threading
    from freefall.my_skydive.uia_helper import PersistentUIAWorker

    w = PersistentUIAWorker()
    assert isinstance(w._lock, type(threading.RLock()))
    # Acquiring twice in the same thread must never deadlock
    with w._lock:
        with w._lock:
            assert True


def test_app_paths_chrome_lookup_safe():
    from pathlib import Path
    from freefall.my_skydive.shortcuts import find_exact_app_shortcut

    hit = find_exact_app_shortcut("Chrome", desktop_dirs=[], start_menu_dirs=[])
    if hit is not None:
        assert Path(hit).is_file()
        assert hit.lower().endswith("chrome.exe")
