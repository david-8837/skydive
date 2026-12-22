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
