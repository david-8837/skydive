# My Skydive — Progress Log

Base project: **Freefall v0.3.0** (`https://github.com/walidboulanouar/freefall`, MIT license).
Git branch: `my-skydive`

---

## Step 1: Get Freefall running (Pass)

- Cloned Freefall v0.3.0 into `freefall/`.
- **Verified real languages and folders** (corrected from earlier search-result notes):
  - `src/freefall/` — **Python 3.12** "brain" (model adapters, planning loop, safety gate, confirmation rules, voice/STT, MCP server, WebSocket server).
  - `clients/windows/` — **Rust** native Windows client (`freefall-windows.exe`) using Windows.Graphics.Capture, D3D11, WIC JPEG, UI Automation, `SendInput`, and low-level keyboard/mouse hooks (`WH_KEYBOARD_LL`, `WH_MOUSE_LL`).
  - `clients/core/` and `clients/protocol/` — Shared Rust client core and protocol crates.
  - `clients/linux/` — Rust Linux preview client.
  - `app/` — Swift native macOS app (not used on Windows).
  - `clients/windows/packaging/` — WiX 5 MSI packaging scripts (`build-msi.ps1`, `Freefall.wxs`).
- **Windows preview status:** Builds cleanly (`C:\ft\debug\freefall-windows.exe`) using `$env:CARGO_TARGET_DIR = "C:\ft"` (to avoid Windows 260-char path limits). On Windows v0.3.0 is a **CLI preview only** — there is no floating panel GUI, settings screen, or teach-mode overlay window on Windows yet.
- **Installed dependencies:** Created `.venv` with `uv` (Python 3.12.11) and installed Freefall + 44 pinned packages. Zero new system software installed (Git, Python, `uv`, Node.js, Rust were already installed).
- **Tests run:**
  - Rust `cargo test -p freefall-windows --locked`: **93 passed, 0 failed** (86 unit + 2 connection hint + 1 brain platform + 4 e2e Windows tests).
  - Offline demo (`fake:demo` brain + `freefall-windows.exe --fake --mode dry-run --text "hi"`): **Pass** (`ok=true` on all 5 steps, exit code 0).
  - Note: Running the *entire* Python test suite at once hung on Windows inside one macOS/socket test around 19% (and one file inside the broad 49-file glob); targeted Windows/provider/platform pytest suites run cleanly.

---

## Step 2: Connect Gemini (Pass)

- Saved user's Google AI Studio key into the Windows User environment variable `GEMINI_API_KEY` (never written into code, logs, or the git repository).
- Verified Freefall's `GeminiProvider` (`src/freefall/providers/gemini.py`) works directly with the `x-goog-api-key` header and the user's key:
  - `GET /v1beta/models`: **HTTP 200** (42 Gemini models visible).
  - Sample models available: `gemini-3.1-flash-lite`, `gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-3-flash-preview`, `gemini-3.1-pro-preview`, `gemini-4-argon`, `gemini-4-carbon`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-helium`, `gemini-2.5-computer-use-preview-10-2025`.
  - Tiny text request with `GeminiProvider('gemini-3.1-flash-lite')`: answered `"Hello, how are you?"`.
  - `freefall doctor --ping --ping-spec gemini:gemini-3.1-flash-lite`: **`ok  first token 1278 ms, total 1279 ms, reply 'ok'`**.
- Verified other providers (`openai`, `anthropic`, `openrouter`, `ollama`, `fake:demo`) remain untouched and working.
- Next: Add a Windows app settings store (outside the repo at `%USERPROFILE%\.my-skydive\settings.json`) and a fake-reply unit test for Gemini so tests pass without needing a live key.

---

## Step 3: Own branding and settings screen (Pass)

- Added `src/freefall/my_skydive/` desktop app branded **My Skydive** (window title, Start Menu shortcut, About dialog).
- Kept Freefall's MIT `LICENSE` untouched and credited Freefall (`github.com/walidboulanouar/freefall`) in the About dialog and report.
- Built the **Settings** dialog (`app.py`) with: model provider, model name, model speed (`Default` / `Fastest`), action speed (`Deliberate` / `Balanced` / `Fast`), global shortcut, voice/text shortcut, capture mode (`screenshot` / `live`), optional limit-to-one-app (`Private mode`), note text color picker, external API key input (saved outside the repo), custom instructions box, and Save button.
- Settings persist across restarts in `%USERPROFILE%\.my-skydive\settings.json` (outside the project folder).

## Step 4: Small features (Pass)

- **Custom instructions:** Added to every system prompt sent to the model.
- **Action speed:** `Deliberate` (0.65 s), `Balanced` (0.22 s), `Fast` (0.05 s) pacing between steps.
- **Voice/text switch + mute:** Button and `Ctrl+D` shortcut switch between voice and text in one session; Mute button saves state.
- **Global shortcut:** `Ctrl+Space` default (changeable in Settings) via Win32 `RegisterHotKey`, plus background double-`Esc` emergency stop.
- **Floating top-center panel:** Compact always-on-top bar with status badge, mode switch, text box, Voice/Text, Mic, Mute, Send, Stop, Clear Marks, Settings, and About.

## Step 5: Teach mode (Pass)

- Built transparent, click-through, topmost Windows overlay (`src/freefall/my_skydive/overlay.py`) using Win32 layered/transparent flags (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`).
- Supports `arrow`, `circle`, `box`/`highlight`, `point`, `note`, and `clear`.
- Uses the user's chosen `note_text_color` from Settings.
- Mode switch in panel: **Do it for me** vs **Show me how**. In **Show me how** mode, the prompt explicitly forbids clicking/typing/sending/deleting and only runs overlay draw operations.
- Tested drawing 4 marks over a throwaway Notepad window and clearing them cleanly.

## Step 6: Live screen streaming with Gemini Live (Pass)

- **Before (Screenshot mode, `gemini-3.1-flash-lite` HTTPS SSE):**
  - Capture (`mss` + JPEG 1280px, 5 runs): avg **69.0 ms** (min 48.4 ms, max 146.5 ms), single frame **88 KB**.
  - Full turn (`capture + model + response`): capture **47.6 ms**, model **6666.0 ms**, total **6778.5 ms** (`reply='OK'`).
- **After (Live mode, `gemini-4-live` WebSocket `BidiGenerateContent`):**
  - Direct live test (1024px JPEG): **2792.1 ms** (`reply='OK.'`).
  - Full `run_request` (1280px JPEG + system prompt): capture **161.6 ms**, model **4314.5 ms**, total **4558.8 ms** (`reply='OK.'`).
- Wired `live` and `screenshot` options into Settings, with automatic fallback to `screenshot` if Live fails before replying.
- Kept privacy consent dialog before first capture/send and optional single-app (`private_app`) limit in Settings.

## Step 7: Rust capture module (Skipped — not needed)

- Measurements show Python screen capture is only **48–69 ms** (**0.7%–3.5%** of total turn time). Waiting on the remote Gemini API is **96.5%–99.3%** of total turn time.
- Freefall's Windows client (`freefall-windows.exe`) also already includes native Rust capture (`Windows.Graphics.Capture` + D3D11 + WIC JPEG).
- Therefore, adding another Rust capture extension module is **not justified**.

## Step 8: Windows installer / launcher (Partial — Start Menu shortcut installed; MSI skipped)

- WiX 5 (`wix`), Inno Setup (`iscc`), NSIS (`makensis`), and PyInstaller are **not installed** on this laptop. Per Rule 5, we skipped installing large external packaging software.
- Created a zero-install one-click launcher (`My Skydive.cmd`) and installed a per-user Start Menu shortcut:
  `C:\Users\thdav\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\My Skydive.lnk`
- Tested full app launch, confirmation checks, double-`Esc` logic, Teach Mode overlay drawing, Clear Marks, and Stop on a throwaway blank Notepad window: **Pass**.
