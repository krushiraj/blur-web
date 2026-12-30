# UI Setup + Launcher — Implementation Plan

Status: ready to implement. No code from this plan has been written yet.
Audience: implementer (including a slower/weaker model). Follow the phases in order; do not skip the tests in each phase.

## 1. Goal

Give a non-terminal user a double-clickable, Blur-menu-styled control panel that:

1. Finds and validates the user's own Blur game folder (and the Microsoft VC++ 2008 runtime if needed).
2. Stores the chosen paths and preferences in a config file.
3. Runs the existing `setup.sh` (and optional shader/WebGPU builds) while streaming progress and logs into the UI.
4. Launches and stops the game via the existing `play.sh`, without the user ever opening a terminal.
5. Remembers settings (game path, player name, renderer, HUD, LAN, port) and shows clear repair/rebuild actions.

Out of scope for v1:

- Downloading or bundling Blur, `msvcr90.dll`, or any game data.
- Packaging a DMG/installer/distributable app. The `.app` lives in the repo and runs in place.
- Windows native. (WSL users still use the existing scripts.)
- Reimplementing build logic. The launcher **must call** `setup.sh`, `tools/build_wgsl_pack.sh`, `tools/build_shader_cache.sh`, and `play.sh`; it is a UI and process wrapper only.
- Multiplayer lobby, mod manager, save editor.

## 2. Locked design decisions

Do not re-litigate these while implementing.

| Decision | Choice |
|---|---|
| UI tech | Local web app served by a Python 3 standard-library HTTP server, rendered in the user's existing browser. No Electron, Tauri, Node runtime, CDN, external fonts, or frontend build step. |
| Backend | `tools/launcher/server.py` + helper modules, Python 3.8+, stdlib only. |
| Native launch | macOS `.app` bundle (`tools/launcher/Blur Launcher.app`) whose executable is a small shell script that finds a working `python3`, starts the server, and opens the browser. Plus `tools/launcher/launch.sh` for CLI/Linux fallback. |
| Config | Per-user JSON at `$XDG_CONFIG_HOME/blur-web/config.json` or `~/.config/blur-web/config.json`; override with `BLUR_LAUNCHER_CONFIG` for tests. Atomic writes. Build state stays in repo `.setup/`. |
| Install action | Runs `setup.sh` with argv list (never `shell=True`), `--yes` or `--skip-deps`, and the chosen options. Streams stdout/stderr + watched log files. |
| Play action | Runs `play.sh --port N --no-open ...`, parses its printed `page: URL`, opens a new browser tab, keeps launcher tab as the Stop/control page. |
| Auth | Bind `127.0.0.1` only, random token in URL sets an HttpOnly SameSite=Strict cookie; all `/api/*` require the cookie. Check Origin on mutating requests. |
| Visual style | Original CSS/SVG evoking the Blur menu: dark, neon cyan/magenta, huge italic condensed uppercase, slanted panels, animated background. **No game screenshots, rips, fonts, logos, UI textures, or trademark artwork.** |
| Single instance | `flock` on `config_dir/launcher.lock`; a second launch opens the existing server URL and exits. |

## 3. Constraints and invariants

- Never ship or download any Blur file, `Blur.exe`, `msvcr90.dll`, shaders, or lifted code. The UI only points at files the user selects locally.
- Do not change the meaning of existing scripts or their CLI flags. The only allowed change to `setup.sh` is the path-quoting patch in §6.4.
- No `shell=True`, no `os.system`, no string interpolation into shell commands. Pass argv lists to `subprocess.Popen`/`run`.
- Never use `innerHTML` with data from config, state, logs, or error messages in `app.js`; use `textContent` / `createElement` / `createTextNode`. This prevents XSS from log lines and paths.
- Server binds `127.0.0.1` on an OS-chosen free port; never `0.0.0.0`. `play.sh --share` is the only thing allowed to bind wider, and only after the user enables it in Settings.
- Paths may contain spaces, `'`, `"`, parentheses, and unicode. Test with a path containing spaces.
- Tests must not touch the real `~/.config`, real game files, or start a real game.
- Use `yarn` not `npm` if any JS tooling is ever added (none should be needed).
- Do not commit generated artifacts; check `git status` before finishing. Never push.

## 4. Architecture

```
Blur Launcher.app (macOS) / launch.sh
        │ finds working python3, starts
        ▼
tools/launcher/server.py  (127.0.0.1:<random port>, stdlib ThreadingHTTPServer)
   ├─ serves tools/launcher/static/{index.html,style.css,app.js}
   ├─ /api/*  JSON: state, config, validate, pick, job, game, logs, open, quit
   ├─ SSE /api/job/events  streams setup/addon job events
   ├─ job runner: subprocess.Popen(argv, start_new_session=True, cwd=repo root)
   │     └─ setup.sh / tools/build_wgsl_pack.sh / tools/build_shader_cache.sh
   └─ game runner: play.sh ... --no-open
         └─ prints "Starting Blur... page: URL" → tab opened by the launcher page

User browser tab (launcher) ──fetch/EventSource──► local server
Game tab (play.sh host) ──WebSocket──► port/harness/blurrt (existing, unchanged)
```

Two independent processes can be alive: the launcher server (until Quit/close) and at most one game (or one setup job). Setup job and game must not run simultaneously? Setup and game cannot both run: refuse `game/start` while a setup/addon job is active, and refuse `job/start` while the game is running (setup rewrites `blurrt` and logs, game holds port/files). Return 409 with a clear message.

## 5. New and changed files

```
tools/launcher/
  config.py              # config path, defaults, load/save, sanitize, hashes, validators
  jobs.py                # Job, JobManager, LogTailer, SSE event buffer, process-group control
  game.py                # GameManager: start/stop play.sh, URL parsing, state
  server.py              # HTTP handler, auth, routes, single-instance lock, main()
  static/
    index.html           # static screens/templates, hidden sections, no inline JS
    style.css            # visual system + responsive + reduced-motion
    app.js               # state machine, API calls, SSE, DOM updates
  launch.sh              # find working python3, run server.py --open
  Blur Launcher.app/
    Contents/Info.plist
    Contents/MacOS/blur-launcher   # shell wrapper -> ../../../launch.sh --open
  tests/
    test_config.py
    test_validation.py
    test_parse.py
  README.md              # how to run, permissions, troubleshooting
docs/UI_LAUNCHER_PLAN.md # this file (already created)
README.md                # short "Desktop launcher" section + project layout line
.gitignore               # add __pycache__/ only
setup.sh                 # ONLY the §6.4 quoting patch
```

Do not create a package `__init__.py` requirement; `server.py` can import sibling modules because Python puts the script directory on `sys.path`. Run everything with `python3 tools/launcher/server.py` or `python3 -m unittest discover -s tools/launcher/tests -t tools/launcher`.

## 6. Backend details

### 6.1 Config (`config.py`)

Path: `os.environ.get("BLUR_LAUNCHER_CONFIG")` else `Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "blur-web" / "config.json"`. Create parent dir with mode `0o700`. Write file with temp file in the same dir, `os.chmod(tmp, 0o600)`, `os.replace(tmp, target)`.

Schema and defaults:

```json
{
  "version": 1,
  "gamePath": "",
  "crtPath": null,
  "setup": {
    "webgpu": true,
    "shaders": false,
    "interpOnly": false,
    "installDeps": true,
    "force": false,
    "jobs": null
  },
  "play": {
    "playerName": "",
    "renderer": "webgpu",
    "port": 8765,
    "hud": false,
    "lan": false,
    "share": false
  }
}
```

Rules:

- `load_config()` returns defaults deep-copied if file missing. If JSON is corrupt or wrong top-level type, rename it to `config.json.corrupt-<unix-ts>`, return defaults, and record a warning in the state (`configRecovered: true`). Unknown keys are ignored; missing keys take defaults. Only accept keys with the right types; otherwise fall back to the default for that key.
- `save_config(cfg)` validates/clamps:
  - `gamePath`: stripped string; empty allowed.
  - `crtPath`: `None` or non-empty stripped string.
  - booleans cast only from real bools (JSON), never from strings.
  - `setup.jobs`: `None` or int clamped 1..256.
  - `play.renderer`: `"webgpu"` or `"webgl2"`, default `"webgpu"`.
  - `play.port`: int clamped 1024..65535, default 8765.
  - `play.playerName`: run through `sanitize_name()`.
- `sanitize_name(s)` must match `port/harness/play.sh`: keep only `[A-Za-z0-9 _-]`, keep first 15 characters, strip trailing spaces; if result empty return `""` (caller substitutes default).
- `default_player_name()`: mirror `play.sh`: `id -F` first whitespace-separated word if non-empty, else `$USER`; run through `sanitize_name`; fallback `"player"`.
- Constants (single source for UI validation, duplicate of `setup.sh`):
  - `BLUR_SHA256 = "7ef92b57bfd8741cf3de44225e3586c99d7365d7e212b86b3229fbb7d99deee9"`
  - `CRT_SHA256 = "ed0170d3de86da33e02bfa1605eec8ff6010583481b1c530843867c1939d2185"`
  - Add a unit test that regex-reads `setup.sh` and asserts both strings match.
- `sha256_file(path)` streams in 1 MB chunks.
- On launcher start, if `cfg.gamePath` is empty and `.setup/game.path` exists, prefill `cfg.gamePath` from `Path(.setup/game.path).read_text().parent` (the file stores the linked `Blur.exe` path). Do not crash if unreadable.

### 6.2 Game path + CRT validation (`config.py` helpers)

`resolve_game(path: str) -> dict`:

- `Path(os.path.expanduser(path.strip()))`; require absolute path (`is_absolute()`), else error `"Use an absolute path"`.
- If it is a file named `blur.exe` case-insensitively: `exe = file`, `gameDir = parent`.
- If directory: search for `blur.exe` case-insensitively: check `<dir>/Blur.exe` first, then walk depth ≤3 sorted for determinism (mirror `setup.sh`'s `-maxdepth 3 -iname blur.exe -type f | head -1`). If none, error `"No Blur.exe found in this folder"`.
- If path does not exist, error `"That path does not exist"`.
- Validate `exe` is a regular file; compute `sha256`; `hashMatches = sha == BLUR_SHA256`.
- `cachePresent = (gameDir / "cache").is_dir()`.
- Return dict; never raise for expected user errors; return `{"ok": false, "error": "..."}`.

`resolve_crt(game_dir, crt_arg, force) -> dict` mirrors `setup.sh` order:

1. Explicit `crt_arg` (expanded; must exist and be a file):
   - basename lower == `msvcr90.dll`: accept if sha matches `CRT_SHA256`, or if `force`; else warning, continue to autodetect.
   - basename lower ends with `.exe`: accept as redist (setup extracts; kind `"redist"`), no hash check.
   - any other basename: return error `"Choose msvcr90.dll or vcredist_x86.exe"` (blocking; do not silently continue).
2. `game_dir/msvcr90.dll`, then `game_dir/../msvcr90.dll`.
3. First `vcredist_x86.exe` under `game_dir` at max depth 3 (sorted).
4. Return `{effectivePath, source: "user"|"game-dir"|"parent"|"game-vcredist"|null, kind: "dll"|"redist"|null, hashMatches: bool|null, warnings: [...]}`.

`validate_game(path, crt_path=None, force=False) -> dict` (used by `POST /api/validate-game`):

```json
{
  "ok": true,
  "gamePath": "/abs/folder",
  "exePath": "/abs/folder/Blur.exe",
  "exeSha256": "...",
  "expectedSha256": "...",
  "hashMatches": true,
  "cachePresent": true,
  "crt": { "...resolve_crt result..." },
  "blocking": [],
  "warnings": ["..."]
}
```

- `ok = (len(blocking) == 0)`.
- Blocking messages: path/exe errors; hash mismatch when `not force`; no valid CRT found (`"msvcr90.dll (VC++ 2008, 9.0.21022.8) not found. Put msvcr90.dll/vcredist_x86.exe in your Blur folder or choose it."`); explicit invalid crt extension.
- Warnings: hash mismatch when `force` (`"Unsupported Blur.exe build; setup may be incomplete"`); missing `cache/` (`"No cache/ folder next to Blur.exe; check this is the complete install"`); explicit dll hash mismatch skipped.
- `gamePath` is the normalized **folder** to save in config. Setup command uses `exePath`, avoiding ambiguity when a folder has two `Blur.exe` files.

### 6.3 Command construction (pure functions, unit-tested)

`build_setup_cmd(cfg, validation) -> list[str]` (in `jobs.py` or `config.py`):

```python
cmd = [str(ROOT / "setup.sh"), validation["exePath"]]
if crt: cmd += ["--crt", crt_effective_path]          # from validation["crt"]["effectivePath"]
cmd += ["--yes"] if cfg["setup"]["installDeps"] else ["--skip-deps"]
if cfg["setup"]["webgpu"]: cmd += ["--webgpu"]        # note: setup.sh --webgpu also builds shader cache
elif cfg["setup"]["shaders"]: cmd += ["--shaders"]
if cfg["setup"]["interpOnly"]: cmd += ["--interp-only"]
if cfg["setup"]["force"]: cmd += ["--force"]
if cfg["setup"]["jobs"]: cmd += ["--jobs", str(cfg["setup"]["jobs"])]
```

- Always exactly one of `--yes` / `--skip-deps` so setup never waits on `/dev/tty`.
- Do not pass `--crt` when `effectivePath` is null (validation would have blocked anyway).
- Standalone add-on commands: `[ROOT/"tools/build_wgsl_pack.sh"]` (kind `"wgsl"`) and `[ROOT/"tools/build_shader_cache.sh"]` (kind `"shaders"`). Only allowed when `re/dump/blur_runtime.bin` exists and no setup job runs. `wgsl` may install brew/cargo packages itself; the UI must disclose that when `installDeps` is off. Keep it simple: allow standalone builds regardless, with a note in the UI.
- Refresh UI state after any job; the source of truth is files, not exit codes alone:
  - linked exe: `ROOT/game/extracted/BLUR/Blur.exe` exists
  - runtime: `ROOT/port/harness/blurrt` exists and executable
  - mode: `ROOT/.setup/mode` text, `"lifted"` or `"interp"` or missing
  - setup done marker: `ROOT/.setup/setup.done`
  - WebGPU pack: `ROOT/port/harness/web/blur.wgslpack.gz` exists
  - shader cache: `ROOT/port/harness/web/shaders.bin` exists
  - linked game path from `ROOT/.setup/game.path` (parent dir) for change detection

`build_play_cmd(cfg, port) -> list[str]`:

```python
cmd = [str(ROOT / "play.sh"), "--port", str(port), "--no-open"]
if cfg["play"]["renderer"] == "webgl2": cmd += ["--webgl2"]
if cfg["play"]["hud"]: cmd += ["--hud"]
if cfg["play"]["lan"]: cmd += ["--lan"]
if cfg["play"]["share"]: cmd += ["--share"]
name = sanitize_name(cfg["play"]["playerName"]) or default_player_name()
cmd += ["--name", name]
```

- Before spawning, write `name` to `ROOT/port/harness/.playername` (atomic, best-effort) so terminal `play.sh` agrees with the launcher.
- `pick_free_port(preferred)`: try binding `127.0.0.1:port` with `SO_REUSEADDR` (same idea as `play.sh`'s Python check); on failure try `preferred+1` up to 30 tries; return chosen int. Port is only a hint — `play.sh` still checks and re-tries.
- `play.sh` prints `Starting Blur... page: http://127.0.0.1:<port>/#...` (line 75 before `exec`). `GameManager.start()` waits up to 30 s for a line matching `(https?://[^\s]+)` after `page:` (or any `http://127.0.0.1:\d+`), returns that URL. On timeout/early exit: terminate group if still alive, return error with last 20 output lines.
- Output of `play.sh` can include `note: WebGPU is the default, but the WGSL shader pack is not built yet...` and interpreter warning; capture these lines and return as `warnings` on the start response; also store in game state for the Playing screen.

### 6.4 Required `setup.sh` path-quoting patch

The existing CRT loop splits paths on spaces (`for c in $CANDS`), which breaks UI-selected files in a folder like `My Games/Blur`. Make ONLY this change around lines 194–208:

Replace:

```sh
  CANDS=""
  [ -n "$CRT_ARG" ] && CANDS="$CRT_ARG"
  CANDS="$CANDS $GAME_DIR/msvcr90.dll $GAME_DIR/../msvcr90.dll"
  for c in $CANDS; do
```

with:

```sh
  CANDS=()
  [ -n "$CRT_ARG" ] && CANDS+=("$CRT_ARG")
  CANDS+=("$GAME_DIR/msvcr90.dll" "$GAME_DIR/../msvcr90.dll")
  for c in "${CANDS[@]}"; do
```

and replace the `vcredist` find loop:

```sh
    for c in $(find "$GAME_DIR" -maxdepth 3 -iname 'vcredist_x86.exe' -type f 2>/dev/null | head -n 3); do
      extract_crt_from_redist "$c" && break
    done
```

with a `while IFS= read -r` loop over the same `find` output:

```sh
    while IFS= read -r c; do
      [ -n "$c" ] || continue
      if extract_crt_from_redist "$c"; then break; fi
    done <<< "$(find "$GAME_DIR" -maxdepth 3 -iname 'vcredist_x86.exe' -type f 2>/dev/null | head -n 3)"
```

Keep behavior otherwise identical. Verify with `bash -n setup.sh` and a manual run of `./setup.sh --help`.

## 7. Server spec (`server.py`)

### 7.1 Startup, lock, auth

- `ROOT = Path(__file__).resolve().parents[2]` (never rely on cwd: Finder launches apps with cwd `/`).
- Args: `--open` (open browser on start), `--no-open` (default, for tests). Use `argparse`.
- Single instance:
  1. Resolve config dir; create with `0o700`.
  2. Open `config_dir/launcher.lock`; `fcntl.flock(fd, LOCK_EX | LOCK_NB)`.
  3. If lock fails: read JSON `{port, token}` from the file (retry briefly if empty), open `http://127.0.0.1:<port>/?t=<token>` via OS opener if `--open` (do this even if second process got `--no-open`? No: respect `--open`; `.app` always passes `--open`), exit 0.
  4. If lock acquired: generate `token = secrets.token_urlsafe(32)`, create `ThreadingHTTPServer(("127.0.0.1", 0), Handler)` (daemon threads), get port, write `{pid, port, token}` to lock file (mode 600, flush/fsync), `chmod 600`. Serve forever.
  5. On cleanup (finally/signal): stop game and active job (terminate process groups), close server, unlock (process exit releases flock). Do not delete lock file; flock is the source of truth.
- Signal handling: install handlers for `SIGINT`/`SIGTERM` that set a `threading.Event`; `main` waits on it and runs cleanup. Avoid doing heavy work directly in signal handler. `serve_forever` can run in main thread with `signal.signal` handler calling `threading.Thread(target=server.shutdown).start()` or loop `handle_request` with timeout; pick one and keep it simple.
- Auth:
  - `GET /?t=<token>`: constant-time compare (`hmac.compare_digest`); on match respond `303 See Other`, `Location: /`, `Set-Cookie: blur_launcher=<token>; HttpOnly; SameSite=Strict; Path=/`, then serve on redirect. Wrong/missing `t` and no valid cookie → 403 plain text `"Open Blur Launcher from the app."`.
  - All `/api/*` and `/static/*` require `Cookie: blur_launcher=<token>`; else 403.
  - For POST/DELETE, if `Origin` header present it must equal `http://127.0.0.1:<port>`; else 403. Reject request body > 1 MB. Parse JSON; bad JSON → 400.
  - `GET /api/health` may be unauthenticated and returns `{"ok": true}` only (used by scripts; no secrets).
- Do not enable CORS. Add `Cache-Control: no-store` on API and static files. Serve static only from `tools/launcher/static/` via whitelist of filenames (`index.html`, `style.css`, `app.js`) or resolved-path-under-static check; reject `..`.
- `open_url(url)`: on Darwin `Popen(["open", url])`; Linux `Popen(["xdg-open", url])`; fallback `webbrowser.open`. Never block server waiting for browser.

### 7.2 HTTP API

All JSON unless noted. Success responses 200; validation/user errors 400 with `{"error": "..."}`; conflicts 409; unexpected 500 with `{"error": "..."}` (log traceback to stderr, don't leak paths to UI beyond message).

| Method | Path | Request | Response / behavior |
|---|---|---|---|
| GET | `/` | optional `?t=` | auth handshake + `index.html` |
| GET | `/static/<file>` | — | whitelisted static file |
| GET | `/api/state` | — | full state (below) |
| POST | `/api/config` | partial cfg: any of `gamePath`, `crtPath`, `setup`, `play` | deep-merge allowed keys, validate/sanitize, save, return `{state}` |
| POST | `/api/validate-game` | `{path, crtPath?, force?}` | `validate_game()` result (§6.2) |
| POST | `/api/pick` | `{kind: "dir"|"file"}` | `{path: "/abs/..." , canceled: false}` or `{path: null, canceled: true}` or `{unsupported: true}` (see §7.4) |
| POST | `/api/job/start` | `{kind: "setup"|"wgsl"|"shaders"}` | 200 `{job}`; 409 if job/game active; 400 if setup invalid (re-run validation on saved config; include blocking list) |
| POST | `/api/job/cancel` | `{}` | cancel active job, return `{state}` (no-op 200 if none) |
| GET | `/api/job/events` | — | SSE stream (§7.3) |
| POST | `/api/game/start` | `{}` | 200 `{url, port, warnings}`; 409 if already running (include `game`); 409 if job active; 400 if not ready (message from `readyReason`) |
| POST | `/api/game/stop` | `{}` | stop group, return `{state}` |
| GET | `/api/log` | `?name=setup|wgsl|shaders|game&tail=200` | `{lines: ["..."]}` last N lines from `.setup/launcher/<name>.log`; unknown name 400; missing file `{lines: []}` |
| POST | `/api/open` | `{target: "logs"|"game"|"repo"}` | open OS file manager on `.setup/launcher`, linked game dir, or repo root; whitelist only; `{ok: true}` |
| POST | `/api/quit` | `{}` | respond 200 `{ok:true}`, then stop job/game and shut down server (use a short timer/thread after response flush) |

`GET /api/state` response (exact shape; extra keys allowed but keep these):

```json
{
  "os": "Darwin",
  "arch": "arm64",
  "repoRoot": "/abs/repo",
  "config": { "...full cfg..." },
  "configRecovered": false,
  "defaults": { "playerName": "Krushi" },
  "derived": {
    "linkedGameDir": "/abs/... | null",
    "gameDir": "/abs/... | null",
    "exeFound": true,
    "runtime": { "blurrt": true, "mode": "lifted|interp|missing", "setupDone": true },
    "addons": { "wgslpack": true, "shadercache": false, "runtimeDump": true },
    "readyToPlay": true,
    "readyReason": "",
    "gamePathChanged": false
  },
  "warnings": ["..."],
  "job": null,
  "game": { "running": false, "url": null, "port": null, "startedAt": null, "exitCode": null }
}
```

`warnings` computation (in order): no `config.gamePath` → `"No game folder selected."`; no linked exe → `"Setup has not linked the game files yet."`; mode `interp` → `"Interpreter-only build: gameplay will be a slideshow."`; `gamePathChanged` (config.gamePath nonempty and resolved differs from `.setup/game.path` parent) → `"Game folder changed since the last setup; run Setup again."`; play.renderer `webgpu` and no wgslpack → `"WebGPU shader pack is not built; the game page will fall back to WebGL2."`; config.setup.shaders (or webgpu) and no shaders.bin → `"Shader cache is not built; shaders are translated live."`; configRecovered → `"Saved config was unreadable and was reset (backup kept)."`

`readyToPlay = exeFound and runtime.blurrt and not job_active`; `readyReason` is `""` or a human sentence (`"Run Setup first."`, `"Setup is running."`). `gamePathChanged` compares `Path(config.gamePath).expanduser().resolve()` to linked dir realpath when both exist; false if config path empty.

`POST /api/job/start` for `setup` must recompute validation from saved config (`validate_game(cfg.gamePath, cfg.crtPath, cfg.setup.force)`); if `not ok`, return 400 `{error: "Fix the setup issues first", blocking: [...]}`. Do not trust frontend validation. Save `gamePath = validation.gamePath` (normalized) and `crtPath = validation.crt.effectivePath` to config before spawning. For `wgsl`/`shaders` require `ROOT/re/dump/blur_runtime.bin` exists else 400 `"Run Setup first."`.

`POST /api/game/start` pre-check `derived.readyToPlay`; compute `port = pick_free_port(cfg.play.port)`; write `.playername`; call `GameManager.start()`. On success return URL/warnings. If the child exited before printing a URL, return 500 `{error, output: [last 20 lines]}`.

### 7.3 Jobs, SSE, and log tailing (`jobs.py`)

- `Job` fields: `id` (uuid hex or incrementing), `kind`, `proc`, `cmd`, `state` in `running|done|failed|canceled`, `exit_code`, `started_at`, `stage` (`{step, total, title} | null`), `events: deque(maxlen=4000)`, `canceled: bool`. Events appended under a `threading.Condition`; SSE readers wait on it.
- Spawn: `subprocess.Popen(cmd, cwd=ROOT, stdout=PIPE, stderr=STDOUT, text=True, bufsize=1, start_new_session=True, env={**os.environ, "PYTHONUNBUFFERED": "1"})`. Ensure `.setup/launcher/` exists. Open `.setup/launcher/<kind>.log` in write mode, truncate per run; write every stdout line + tailed log lines (prefix tailed lines with `[filename] ` maybe; keep plain for simplicity).
- Reader thread: for each line from `proc.stdout`, strip trailing `\r\n`, strip ANSI (`\x1b\[[0-9;?]*[A-Za-z]`), truncate to 600 chars, append `{"type":"log","line":..., "source":"setup"}`; if it matches stage regex (below), append `{"type":"stage","step":int|None,"total":9,"title":...}` and update `job.stage`. Write to log file and notify condition. On EOF, `proc.wait()`; set state (`done` if 0, `failed` otherwise, unless `canceled`), append `{"type":"done","ok":exit==0 and not canceled,"exitCode":exit,"canceled":canceled}`; save final job snapshot as `last_job` for reconnect; notify.
- Stage regex: `^==>\s+(?:(\d+)/9\s+)?(.+?)\s*$` on stripped line. Emit stage for optional lines too (`step: null`, e.g. `"optional: offline shader cache"`, `"optional: WGSL shader pack for WebGPU"`). Keep fixed frontend list of the nine numbered titles; use title from event for display.
- Log tailer thread (only for `kind == "setup"`): every 1.0 s check these files (watch all that exist; track per-file inode + offset; if inode/size shrinks reset offset 0; read appended text, split lines, emit at most 20 lines per file per tick, truncate 600 chars, prefix source filename):
  - `.setup/vkd3d-configure.log`, `.setup/vkd3d-build.log`
  - `.setup/boot-build.log`
  - `.setup/dump-msv.log`, `.setup/dump-exe.log`
  - `.setup/lift.log`, `.setup/lift-extra.log`
  - `.setup/compile.log`
  - `.setup/link.log`
  - `.setup/naga-build.log`
  Files are truncated/replaced by later stages; inode/size check handles it. Stop tailer thread when job ends (join with timeout 2s). Source value is basename; frontend tags it visually.
- `cancel()`: if running, set `canceled = True`, `os.killpg(os.getpgid(proc.pid), signal.SIGTERM)` (catch ProcessLookupError/PermissionError); reader thread observes exit; if still alive after 4 s during cleanup, `SIGKILL` group. Do not block HTTP handler more than ~4 s; can do wait in a worker thread and return state.
- Persist raw setup/addon output log as `.setup/launcher/<kind>.log`; game log `.setup/launcher/game.log` (truncated per game start). `.setup/` is already gitignored.
- SSE handler `GET /api/job/events`:
  - Auth + SSE headers; use HTTP/1.0 by not setting `protocol_version = "HTTP/1.1"`, no `Content-Length`, write `data: <json>\n\n` and `self.wfile.flush()` after each event. Send `: ping\n\n` every 15 s while idle.
  - Under condition lock: choose current job if running, else `last_job`. If neither: send `{"type":"idle"}` and return.
  - Send `{"type":"snapshot","job":{id,kind,state,startedAt,stage}}`, then replay all stored events, then follow live until a `done` event is sent for that job; then return (client closes EventSource on done). If job already finished before connect, replay and close.
  - Bound replay: events deque max 4000; ensure snapshot includes current stage and `done` is never dropped (append done outside deque eviction or check).
- Avoid deadlocks: copy event list under lock then release before writing socket; check for BrokenPipeError/ConnectionResetError and exit silently.

### 7.4 Native path picker

`POST /api/pick` runs a blocking subprocess with timeout 300 s inside the threaded request handler:

- macOS (`sys.platform == "darwin"`):
  - dir: `["osascript", "-e", 'POSIX path of (choose folder with prompt "Choose your Blur folder")']`
  - file: `["osascript", "-e", 'POSIX path of (choose file with prompt "Choose msvcr90.dll or vcredist_x86.exe")']`
  - returncode != 0 (user canceled) → `{path: null, canceled: true}`; success strip newline. Do not accept custom title from client (avoid AppleScript injection).
- Linux: try `zenity --file-selection --directory` / `zenity --file-selection`; if missing try `kdialog --getexistingdirectory` / `kdialog --getopenfilename`; if neither exists → `{unsupported: true}` and UI keeps text field focused with hint "Type or paste the path".
- Other OS: `{unsupported: true}`.
- Always allow manual path entry in UI, so picker failure never blocks setup.

## 8. Frontend (`static/`)

### 8.1 Files and state

- `index.html`: one page, top header (wordmark `BLUR // WEB LAUNCHER`, OS/status pill), six `<section class="screen" hidden>` blocks: `home`, `setup`, `progress`, `settings`, `logs`, `playing`. Use `<template>` for dynamic rows if helpful. No inline `<script>` or inline `style=`; include `<script src="/static/app.js" defer></script>` and `<link rel="stylesheet" href="/static/style.css">`.
- `app.js` plain ES2017, no modules/bundler. State:
  - `state` from `/api/state`; `screen`; `validation` (last validate-game result); `draft` copy of `state.config.setup`; `jobEvents`; `jobId`; `eventSource`; `logsFollow`; `playWarnings`.
  - Helpers: `api(path, body?)` → fetch JSON; on `!res.ok` throw `{message, body}`; `show(screen)` toggles `hidden` and moves focus to heading/main action; `setText(id, s)` using `textContent`; `render()` updates header/status and current screen.
  - On boot: `GET /api/state`, render. If `state.job` running → open Progress screen and attach SSE. If `state.game.running` → Playing screen and start 2 s polling. If first run (no `derived.readyToPlay` and no job) → Home with Setup highlighted/selected.
  - Keyboard: global `keydown`: Escape = back to Home (unless modal open; close modal); on Home ArrowUp/ArrowDown move `aria-selected` menu item, Enter activates, Home/End jump; mouse hover updates selection; Tab order still works normally. Do not hijack keys while typing in input/textarea.
  - Polling: on Playing screen poll `GET /api/state` every 2000 ms; stop on screen change. After game exits, switch to a "Game stopped" card on Playing screen with Play Again / Home.

### 8.2 Screens and interactions

**Home**
- Left: vertical menu in game-menu style: `PLAY BLUR`, `SETUP / REBUILD`, `SETTINGS`, `LOGS`, `QUIT LAUNCHER`. Each item has number `01..05`, title, one-line subtitle. Selected item styled; `aria-selected`.
- Play item disabled-looking (still focusable) when `!derived.readyToPlay`: subtitle shows `readyReason` or `derived.warnings[0]`; activating navigates to Setup (or Progress if job running) instead of starting.
- Right: status card with rows: Game files (`gameDir` or "Not selected"), Runtime (`Lifted` / `Interpreter only` / `Not built`), WebGPU pack (`Ready` / `Missing`), Shader cache (`Ready` / `Optional`), and `gamePathChanged` warning. If add-ons missing and setup done, show small secondary buttons `Build WebGPU pack` / `Build shader cache` that call `/api/job/start` with kind and go to Progress. Show `state.warnings` as amber list.
- Footer: "Bring your own Blur copy. No game files are downloaded or included." Small version text.

**Setup** (one scrollable page with three numbered panels; no multi-step wizard)
- Header `SETUP / INSTALL` + Back.
- Panel 1 `GAME FILES`:
  - Label + path text input (`#gamePath`) + `Browse…` button (POST `/api/pick {kind:"dir"}`; on unsupported focus input). Show helper: "Folder containing Blur.exe (the retail PC copy)."
  - On input `change` or Browse result: call validate; show inline spinner.
  - Validation card: green `Blur.exe found — supported retail build` / red mismatch with found vs expected hash (shortened) / missing; `cache/ folder present` or amber warning; `msvcr90.dll: detected automatically` (show source) or missing.
  - If CRT missing/needs change: CRT path input + `Browse…` (kind file, filters none), helper text with the exact requirement: "Microsoft Visual C++ 2008 runtime (msvcr90.dll 9.0.21022.8, 32-bit). Not included: put msvcr90.dll or vcredist_x86.exe in your Blur folder, or choose the file here." Validation updates immediately.
  - Blocking messages listed in red; warnings in amber. Disable Start Setup while any blocking remains.
- Panel 2 `BUILD OPTIONS` (toggles/checkboxes bound to draft):
  - `Build WebGPU shader pack` (default checked from config) — subtext: "Recommended. Needed for WebGPU; also builds the WebGL2 shader cache. First time may install extra build tools (Homebrew/cargo)."
  - `Build WebGL2 shader cache` (shown unchecked/disabled if WebGPU checked because `--webgpu` implies it; otherwise toggle) — subtext "Optional; reduces first-use hitches."
  - `Install missing build packages automatically` (default checked) — subtext "Uses Homebrew on macOS (asks for nothing). If off, setup passes --skip-deps and fails if packages are missing." If off, show note that WebGPU pack build may still install tools itself.
  - `<details> Advanced` containing: `Interpreter only (fast setup, unplayable slideshow)`; `Parallel jobs` number input (placeholder CPU count, blank = default); `Allow unsupported Blur.exe / msvcr90.dll version (--force)` with red warning text.
  - If existing build: note "Already built: completed stages are skipped. Re-running is safe and is how you change these options."
- Panel 3 `INSTALL` sticky footer/button:
  - Summary text: game folder, CRT source, selected options, "First setup can take minutes to tens of minutes on slower CPUs; it compiles hundreds of MB of C.".
  - Primary button `INSTALL BLUR-WEB` or `REBUILD / APPLY OPTIONS` when `derived.runtime.blurrt` exists. On click: `POST /api/config` with `{gamePath: validation.gamePath, crtPath: validation.crt.effectivePath, setup: draft}`; then `POST /api/job/start {kind:"setup"}`; switch to Progress and attach SSE. Errors shown inline card / toast (do not use `alert` except maybe simple).
- Top-level state: if a job is active when entering Setup, disable controls and show "Setup is running — view progress" button.

**Progress**
- Header `BUILDING` / `INSTALLING`; stage title (from event) or "Starting…".
- Step rail: 9 items with fixed labels: 1 Locate game, 2 Build dependencies, 3 Runtime DLL, 4 vkd3d + Unicorn, 5 Python environment, 6 Bootstrap runtime, 7 Dump image, 8 Lift + compile, 9 Link runtime. Mark done/active/pending based on latest step; optional stage lines appended below (not numbered).
- Progress bar: segmented into 9 steps; fill up to current step (if step null keep full previous). Elapsed timer updated with `setInterval` (mm:ss).
- Log panel: dark monospace `<div id="jobLog">`; append lines via `textContent`; cap at 2000 child nodes (remove first); auto-scroll to bottom if `Follow log` checked (default true; uncheck also on manual scroll up? simple checkbox is enough); preserve log across re-render. Tag tailed source names; style lines containing `error:`/`failed` red, `warning:`/`note:` amber, stage lines cyan (class only, textContent).
- Buttons while running: `Cancel setup` (confirm modal: "Stop setup? Completed stages are kept; you can run Setup again to resume.") → POST `/api/job/cancel`; keep stream until done. While game running, job start is refused.
- On `done` event: close EventSource; `refreshState()`; if `ok`:
  - If optional warnings derived (webgpu requested but pack missing / shaders requested but cache missing) show amber card with message and `Retry WebGPU pack` / `Retry shader cache` buttons (POST `/api/job/start` with kind; reattach SSE).
  - Else green completion card: `READY` + buttons `PLAY BLUR` (calls same start-game flow as Home) and `BACK TO MENU`.
- If failed/canceled: red card with `exitCode`, last ~15 log lines already visible, `View full log` (Logs screen), `Retry Setup` (POST job start again; validation reruns server-side), `Back`. Add regex hints in `app.js` from §8.3.
- On page load with active job: fetch `/api/log?name=<kind>&tail=200` to prefill log then attach SSE (server replays too; dedupe not critical but prefer state snapshot + replay, only use log endpoint when `state.job` exists and SSE hasn't connected; simple approach: rely on SSE replay only since server stores events and replays all; fetch log only on Logs screen).

**Settings**
- Fields bound to config:
  - Player name (text maxlength 15, helper "letters, digits, spaces, _ -; shown to other LAN players"); live sanitize preview.
  - Renderer segmented control: `WebGPU (recommended)` / `WebGL2`. If WebGPU chosen and no pack, amber note "Pack not built; the game page will fall back to WebGL2 unless you build it in Setup." Do not disable.
  - `Show frame-time HUD` checkbox (--hud).
  - `LAN multiplayer (no server)` checkbox (--lan); helper mentions UDP 47801 and game menu.
  - `Share page with other computers on this network` checkbox (--share) with persistent red warning "Anyone who can reach this port controls your game. Only use on a network you trust." Maybe require confirm modal on enabling.
  - Advanced: `Preferred port` number 1024–65535, helper "next free port is used if busy".
- Save button `SAVE SETTINGS` → POST `/api/config` with `{play: ...}`; toast "Saved"; update state. Also allow autosave on change? Prefer explicit Save to keep simple; show dirty indicator. Back returns Home.

**Logs**
- Controls: select `Setup`, `WebGPU pack`, `Shader cache`, `Game` → GET `/api/log?name=...&tail=500`; `Refresh`; `Open logs folder` (POST `/api/open {target:"logs"}`); `Copy` (navigator.clipboard best-effort).
- Render lines in `<pre>` via `textContent`, wrap, max height, scroll; show "No log yet" when empty.

**Playing**
- Heading `NOW PLAYING`; game URL shown and anchor `Open game tab` with `href=url` `target="_blank"` `rel="noopener"`.
- Notes: "Click inside the game page once to allow audio. Use the game tab for fullscreen (F11). Leave this tab open to stop the game."
- Warnings from start response / state displayed amber.
- `STOP GAME` button (POST `/api/game/stop`; show spinner; then refresh state → Home). On state poll if `game.running` false: show "Game stopped (exit code N)" + `PLAY AGAIN` + `BACK TO MENU`.
- On Home Play click: open blank tab synchronously `const w = window.open('', '_blank')`; POST `/api/game/start`; if success set `w.location.href = url` (if `w` null, still go to Playing and show open link), switch to Playing; on error close `w` if opened and show error card with output tail.

**Quit**
- Home `QUIT LAUNCHER`: if job or game active, confirm modal ("Stop the running setup/game and quit?"). On confirm POST `/api/quit`, show "Launcher closed. You can close this tab." and `window.close()` best-effort. If `window.close` fails show message.

### 8.3 Error hints in UI

Map backend/setup log patterns to short hint text shown in failure cards (case-insensitive regex over joined log):
- `different build of Blur.exe` → "Unsupported Blur.exe build. Use the retail copy or enable Advanced → Allow unsupported version."
- `msvcr90.dll.*not found` or `not found.*msvcr90` → "Add msvcr90.dll or vcredist_x86.exe in Setup → Game files."
- `no compiler|xcode-select` → "Install Xcode Command Line Tools (xcode-select --install), then retry."
- `Homebrew is needed` → "Install Homebrew from https://brew.sh, then retry."
- `no working python3|Bad CPU type` → "Install Python 3 (for example: brew install python), then retry."
- `checksum mismatch` → "Download/checksum problem. Retry setup."
- `could not dump` or `vp[0-9]?` → "Image dump failed; check .setup/dump-*.log via Logs."
- fallback → "See the log above and Logs."

Errors are object messages, never `eval`; all dynamic text inserted with `textContent`.

## 9. Visual style spec (Blur-menu inspired, original assets only)

Create tokens in `style.css` `:root`:
- Colors: `--bg:#06080d`, `--bg2:#0b111a`, `--panel:rgba(13,20,30,.92)`, `--line:rgba(150,220,255,.14)`, `--text:#f2f7ff`, `--muted:#8b9ab3`, `--cyan:#22e6ff`, `--blue:#2b7bff`, `--magenta:#ff2e8a`, `--amber:#ffb224`, `--danger:#ff4d68`, `--ok:#4dffa6`.
- Fonts (system only, no downloads): headings/menu `Impact, "Arial Narrow", "Helvetica Neue", "Arial", sans-serif` with `text-transform:uppercase; font-style:italic; font-weight:900; letter-spacing:.03em`; body `-apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif`; paths/logs `ui-monospace, "SF Mono", Menlo, Consolas, monospace`.

Look and components:
- Background: fixed full-viewport layered CSS: near-black base, two large low-opacity radial glows (cyan top-left, magenta right/bottom), slow drifting blurred bokeh circles via pseudo-elements, repeating diagonal speed stripes (`repeating-linear-gradient(115deg, transparent 0 28px, rgba(34,230,255,.035) 28px 30px)`), vignette. Animate only transform/opacity; `@media (prefers-reduced-motion: reduce)` disables all animation/transition.
- Panels: clipped corners with `clip-path: polygon(0 0, calc(100% - 16px) 0, 100% 16px, 100% 100%, 16px 100%, 0 calc(100% - 16px))`; dark translucent gradient, 1px border, inset highlight; accent 3px top bar gradient cyan→magenta on active/primary panels. Do not clip focus outlines away: use inset box-shadow or wrapper for focus.
- Home menu: large stacked items, each `skewX(-6deg)` inner text or slanted left edge; number small cyan; selected item slides right 10px, gets gradient sweep (`linear-gradient(90deg, rgba(34,230,255,.28), rgba(255,46,138,.12) 65%, transparent)`), bright border-left 4px cyan, text white; unselected dim (`--muted`), hover same as selected. Selected marker `▸`/chevron via CSS pseudo-element. Enter/click transition 150ms. Ensure selection remains visible when disabled with reason.
- Buttons: `.btn-primary` gradient cyan→blue with dark text, skewed/clipped; `.btn-ghost` transparent with `--line` border and cyan hover; `.btn-danger` magenta/red border/text; min height 40px; uppercase letter-spacing; `:focus-visible` 2px cyan/white outline offset. Disabled at 45% opacity, cursor not-allowed.
- Status cards/rails: numbered slanted tiles; done = ok color + ✓, active = cyan glow/pulse (reduced-motion: static), pending = muted. Badges pill: green/cyan/amber/red with text, never color-only.
- Log panel: `/` background `#05070b`, 1px border, monospace 12px, color muted; `.log-err` danger, `.log-warn` amber, `.log-stage` cyan; source tag muted uppercase; height ~38vh scrollable; tabs/links cyan.
- Inputs: dark `#0a1018`, border `--line`, 1px; focus cyan border + glow ring; path/name fields monospace; label uppercase small letter-spacing; helper muted 12px. Custom checkboxes/switch styled with accent-color cyan fallback.
- Layout: header 64px; content max-width 1160px centered padding 24px; Home two columns (menu 1.15fr, status 1fr) collapsing under 820px; Setup panels stacked; Progress/Logs single column; responsive works 360px+. No horizontal scroll.
- Copy guidelines: concise game-prompt tone ("SELECT YOUR BLUR INSTALL", "BUILD & INSTALL", "READY TO RACE") but keep helpful explanatory microcopy; no fake stats, no invented version numbers except "Launcher v1".
- Absolute rule: no Blur logo, no game screenshots, no extracted textures/fonts/audio, no Activision/Bizarre marks except descriptive text "Blur" when naming the game. The wordmark is original plain text "BLUR // WEB LAUNCHER".

Accessibility: semantic `<main>`, `<nav>`, headings per screen; `aria-live="polite"` region for stage changes and toasts (not every log line); modals `role="dialog" aria-modal="true"`, focus trap, Escape closes; menu uses `aria-current`/`aria-selected` and real buttons; contrast ≥ 4.5:1 for body; no info by color alone; reduced-motion honored.

## 10. Native wrappers

### 10.1 `tools/launcher/launch.sh` (executable)

```sh
#!/usr/bin/env bash
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
for b in /opt/homebrew/bin/brew /usr/local/bin/brew /home/linuxbrew/.linuxbrew/bin/brew; do
  if [ -x "$b" ]; then eval "$("$b" shellenv)"; break; fi
done
PY=""
for c in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys, venv; assert sys.version_info >= (3, 8)' >/dev/null 2>&1; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  MSG="Blur Launcher needs Python 3.8+ with venv. Install Xcode Command Line Tools (xcode-select --install) or Homebrew Python (brew install python), then open Blur Launcher again."
  if [ "$(uname -s)" = Darwin ] && command -v osascript >/dev/null 2>&1; then
    osascript -e "display alert \"Blur Launcher\" message \"$MSG\"" >/dev/null 2>&1 || true
  fi
  printf '%s\n' "$MSG" >&2
  exit 1
fi
exec "$PY" "$ROOT/tools/launcher/server.py" "$@"
```

Wrapper invokes with `--open`. Allow args pass-through (`launch.sh --no-open` for tests). Do not use `open` itself; server opens browser.

### 10.2 macOS bundle `tools/launcher/Blur Launcher.app`

- `Contents/Info.plist` minimal XML:
  - `CFBundleName` / `CFBundleDisplayName` `Blur Launcher`, `CFBundleIdentifier` `local.blur-web.launcher`, `CFBundleExecutable` `blur-launcher`, `CFBundlePackageType` `APPL`, `CFBundleShortVersionString` `1.0`, `NSHighResolutionCapable` true, `LSMinimumSystemVersion` `11.0`.
- `Contents/MacOS/blur-launcher` (chmod +x, git mode 100755):
  ```sh
  #!/bin/sh
  HERE="$(cd "$(dirname "$0")" && pwd)"
  TOOLS_LAUNCHER="$(cd "$HERE/../../.." && pwd)"
  exec "$TOOLS_LAUNCHER/launch.sh" --open
  ```
  Verify relative path: MacOS -> Contents -> Blur Launcher.app -> launcher (`../../..`). `launch.sh` derives repo root as `../..` from `tools/launcher`.
- Must work when double-clicked from Finder (cwd `/`): all paths derive from `$0`/`__file__`. No Terminal window appears because it's a bundled executable script, not `.command`.
- If launch fails (python missing), `launch.sh` shows `osascript` alert.
- Note in README: macOS may ask "Blur Launcher wants to control System Events"? Plain `osascript` choose file uses Standard Additions; if a permission prompt appears, allow it. Test double-click on clean clone.

### 10.3 Linux fallback

- `tools/launcher/launch.sh --open` works from a terminal/file manager (use `Exec=/abs/path/tools/launcher/launch.sh --open` in a user `.desktop` if desired; do not commit absolute paths). Document that on Linux `zenity`/`kdialog` enables the folder picker; otherwise type the path. `sudo` password prompts in `setup.sh` cannot be answered from the UI; if apt needs sudo, show failure log guidance. UI v1 fully supported on macOS, best-effort Linux.

## 11. Implementation order (do in this order)

### Phase 0 — repo hygiene
- [ ] Add `__pycache__/` to `.gitignore` (only line needed; config/logs already ignored via `.setup/`).
- [ ] Apply the `setup.sh` quoting patch §6.4; run `bash -n setup.sh`; run `./setup.sh --help`.
- [ ] Verify `git status` only shows intended files.

### Phase 1 — config/validation core + tests
- [ ] Write `tools/launcher/config.py`: constants, config paths/load/save/atomic, sanitize/default name, `resolve_game`, `resolve_crt`, `validate_game`, `sha256_file`, `derive_state(root, cfg, ...)` helpers (state derivation may live in server.py but keep pure/testable).
- [ ] Write `tests/test_config.py`: temp config via `BLUR_LAUNCHER_CONFIG`; defaults; atomic save; corrupt recovery; sanitize cases (unicode, punctuation, >15 chars, spaces); hashes match `setup.sh` constants.
- [ ] Write `tests/test_validation.py`: temp dirs with fake `Blur.exe` (mismatch expected), nested depth>3 not found, cache detection, CRT autodetect precedence, explicit dll mismatch blocked unless force, `.exe` accepted, spaces in paths.
- [ ] Run `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tools/launcher/tests -t tools/launcher -v`.

### Phase 2 — jobs, greenfield server, API
- [ ] Write `tools/launcher/jobs.py`: stage parser + tests `test_parse.py` (ANSI strip regex, numbered/optional stage lines, tailer offset reset/truncate, build_setup_cmd/build_play_cmd tests).
- [ ] Write `tools/launcher/game.py`: port picker, name file write, start/wait-for-URL/stop/monitor with process groups.
- [ ] Write `tools/launcher/server.py`: auth/cookie handshake, static serving, API routes, SSE, single-instance lock, `/api/pick`, `/api/open`, `/api/quit`, cleanup on signals.
- [ ] Provide a temporary minimal static/index.html so endpoints can be curl-tested. Verify with curl: 403 without cookie, token redirect sets cookie, `/api/state` shape, `/api/config` persists, `/api/validate-game` rejects missing path without crashing, SSE replays after finishing a short fake job (use a test-only env or temporary command injection? Prefer unit tests for JobManager spawning `python3 -c ...`; do not add prod backdoors).
- [ ] Ensure HTTP handler threads don't crash server on BrokenPipe; daemon_threads true.

### Phase 3 — real setup/play integration
- [ ] Wire `/api/job/start` for setup/wgsl/shaders using §6.3/§7.3; validate before spawn; save normalized paths; cancel.
- [ ] Wire `/api/game/start|stop`; verify URL parsing against real `play.sh` output message; verify stop kills all children (`pgrep -P` / port freed).
- [ ] Test with a real clone if available, or at least run setup failure path (missing game path → validation blocks before spawn; fake game → setup fails at hash check and streams log properly). Never run full long setup just for UI tests unless needed.

### Phase 4 — frontend
- [ ] Write `static/index.html` screens and templates; all copy per §8.
- [ ] Write `static/style.css` tokens, background, menu, panels, buttons, forms, logs, responsive, reduced motion, focus states.
- [ ] Write `static/app.js`: boot/state, API helpers, Home/setup validation/draft/save/start, SSE progress/replay/cancel/done, settings, logs, playing poll/stop, modals, keyboard nav, error hints. No innerHTML for dynamic data.
- [ ] Manual UI walkthrough with mocked/real state; fix layout at 1440, 1024, 800, 390 widths.

### Phase 5 — native wrappers + docs
- [ ] Write `tools/launcher/launch.sh` (chmod +x).
- [ ] Create `Blur Launcher.app/Contents/Info.plist` and `Contents/MacOS/blur-launcher` (chmod +x). Verify double-click opens browser and single-instance behavior.
- [ ] Write `tools/launcher/README.md` (run, permissions, picker alternatives, uninstall = delete config dir; no game files bundled).
- [ ] Update top-level `README.md`: add short "Desktop launcher" subsection under Quickstart (double-click `tools/launcher/Blur Launcher.app` on macOS; first run asks for Blur folder; terminal Quickstart remains); add `tools/launcher/` line to Project layout.
- [ ] Re-read all comments added: only caveats, no narration headers.

### Phase 6 — verification
- [ ] Run every unit test again.
- [ ] Run manual acceptance checklist §12.
- [ ] `git diff --check`, `bash -n setup.sh tools/launcher/launch.sh "tools/launcher/Blur Launcher.app/Contents/MacOS/blur-launcher"`, `git status`, ensure no generated files / no `.setup` / no game data staged.
- [ ] Do not commit unless asked; do not push.

## 12. Manual acceptance checklist (macOS)

1. Clean clone with no `.setup`/`port/harness/blurrt`: double-click `Blur Launcher.app` → browser opens launcher, Home shows Setup required, Play routes to Setup.
2. Setup: choose bad path → clear error; choose folder with `Blur.exe` wrong hash → blocking mismatch with hashes; enable Advanced force → warning and unblocked; choose path with spaces → works.
3. Missing CRT: blocked with instruction; browse file works (`osascript` picker) or paste path; vcredist `.exe` accepted; valid msvcr90.dll accepted; wrong dll blocked unless force.
4. Start Setup with real game (or fake for failure): Progress shows stages 1/9..9/9, elapsed timer, streaming log; cancel during a long step confirms then stops child process group (no orphan `clang`/`setup.sh`); restart resumes/completes. Re-open launcher while job runs → Progress reconnects and replays log.
5. Setup completes: success card; Play opens game tab, launcher Playing shows URL/warnings; game connects/audio after click; Stop returns Home and port is released; closing game tab/host exit updates Playing to stopped.
6. Second double-click while launcher running → focuses/opens existing launcher, no second server; stale lock after kill recovers.
7. Settings persist across launcher restart and app relaunch: player name sanitized and written to `.playername`; WebGL2 choice passes `--webgl2` (verify hash lacks gpu=1), HUD adds `#hud=1`, LAN passes `--lan`, port choice respected, share requires confirm and shows warning.
8. Logs screen shows setup log tail, open folder works, missing logs show "No log yet".
9. Quit with game running confirms, stops game, exits server; no orphan processes.
10. Auth: `curl http://127.0.0.1:<port>/api/state` without cookie → 403; with captured cookie → 200; POST with foreign Origin → 403; server not reachable from LAN IP.
11. Corrupt config file → launcher starts with defaults, keeps `.corrupt-*` backup, shows warning.
12. `prefers-reduced-motion` disables background animation; keyboard-only can navigate Home, Setup inputs, Progress cancel, Settings, modals; focus visible; screen reader labels present; no console errors.
13. `git status` clean of game/generated artifacts; no Blur assets added anywhere in `tools/launcher/`.

## 13. Edge cases / rules

- Two launchers: flock handles; never two servers sharing one config.
- Config save while job runs: allow saving play settings; setup fields edited during job do not affect running job (options captured at start).
- Changing game folder after setup: validation/save shows `gamePathChanged` warning; re-running setup relinks `game/extracted/BLUR` and skips lift/compile when stamps exist. Do not auto-delete stamps; advanced "start over" is out of scope (README troubleshooting still documents manual reset).
- `--force` stays in config; UI must show persistent red warning when it is true and never enable it by default.
- Optional WGSL/shaders stage failure: setup exits 0; state warnings + retry buttons; game still playable via WebGL2.
- If `setup.sh` killed mid-`brew`/mid-`make`: next run may fail on partial state; error log shown; user can retry or follow README reset. Mark job canceled and clearly say "Setup was stopped; click Retry Setup to continue."
- Selling point is "no terminal", but cases truly needing manual work (installing Xcode CLT/Homebrew/Python, sudo apt) get an on-screen instruction with the exact command to copy; do not pretend the UI can do those without user action.
- Keep ui text honest: no fake download progress, no fake percentages; step-based progress only.

## 14. Future (not v1)

- Standalone `.dmg`/copy-to-Applications packaging, app icon.
- Save-file backup/restore screen (port/harness/save/).
- Gamepad navigation in the launcher.
- Automatic update check of repo (requires network; out of scope).

