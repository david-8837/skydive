# MySkydive

A personal, real-time voice and screen desktop agent for **Windows 10/11**, powered by Google Gemini Live and any OpenAI/Anthropic/OpenRouter/local model.

## Features

- **Modern dark desktop UI** — Borderless macOS-style Settings window with native Windows 11 rounded corners, 8× anti-aliased vector icons, traffic-light controls, custom animated dropdown, and instant pre-built tab switching.
- **Single liquid-morphing Dynamic Island** — Compact floating mint pill (`Listening` / `Working` / `Paused`) with overlapping glowing logo that smoothly expands to show replies and contracts back down with spring physics.
- **Real-time voice & screen (`gemini-4-live`)** — Continuous microphone streaming, live screen vision, non-blocking speaker playback, and instant barge-in interruption.
- **Real desktop control & independent green AI cursor** — Opens apps, Desktop shortcuts, and websites directly; clicks, types, presses shortcuts, and scrolls smoothly (`little` / `medium` / `large`) while restoring your real mouse cursor right back.
- **Fast persistent Windows UI Automation** — Background UIA worker locks onto named buttons and inputs without per-click cold starts (never reads password fields).
- **Window management & 1-step web search** — Direct native Win32 tools (`snap_left`, `snap_right`, `minimize`, `maximize`, `restore`, `close`), instant YouTube/Google search (`web_search`), and `save_screenshot` to `Pictures\MySkydive\`.
- **Teach Mode (`Show me how`)** — Click-through transparent overlay that draws arrows, circles, boxes, and notes without clicking or typing.
- **Profile & Persistent Memory** — Dedicated **Profile** and **Memory** tabs stored privately at `%USERPROFILE%\.my-skydive\`. Say *"Remember that..."* or *"Forget..."* during conversation.
- **Built-in safety** — Privacy consent before capture/send, locked confirmations before send/delete/buy/pay/password actions, toggleable tab-close prompt (`Ctrl+W`, `Alt+F4`), and **Esc twice** emergency stop from any app.
- **Standalone Windows Installer** — Includes PyInstaller + Inno Setup 6 scripts to build `MySkydive-Setup-0.1.0.exe`.

## Run from source (Windows)

```powershell
# 1. Create virtual environment & install dependencies
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -e ".[dev,voice]"

# 2. Set your Gemini API key (never commit keys!)
setx GEMINI_API_KEY "YOUR_KEY_HERE"

# 3. Launch MySkydive
.venv\Scripts\python.exe -m freefall.my_skydive
```

Or double-click `My Skydive.cmd`.

## Build the Windows Installer

```powershell
powershell -ExecutionPolicy Bypass -File "scripts\build-my-skydive-installer.ps1"
```

Outputs: `dist\installer\MySkydive-Setup-0.1.0.exe`.

## Run Tests

```powershell
.venv\Scripts\python.exe -m pytest tests/test_my_skydive.py -v
```

## Shortcuts

- **`Ctrl + Space`** (customizable): Open / toggle inline text box
- **`Ctrl + D`** (customizable): Pause / resume live session
- **`Esc` twice within 1 second**: Emergency stop from any app

## License & Open-Source Attribution

**MySkydive** is released under the **MIT License** (see [LICENSE](LICENSE)).

This project builds on open-source components from [Freefall](https://github.com/walidboulanouar/freefall) (MIT License, Copyright © Freefall contributors) and incorporates window/search/ordered-frame patterns inspired by [Jiwa](https://github.com/AryaBandhu/jiwa) (MIT License, Copyright © Aryabandhu and Yashu Developer).
