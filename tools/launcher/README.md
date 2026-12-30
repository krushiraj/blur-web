# Blur Launcher

Local UI for setting up and launching blur-web without using the terminal.

## Run

macOS:

- Double-click `Blur Launcher.app` in the repo root (or `tools/launcher/Blur Launcher.app`)
- Or double-click `launch.command` in the repo root to see server output in Terminal

From a terminal (macOS/Linux):

```sh
./launch.command           # or: ./tools/launcher/launch.sh --open
```

Or directly:

```sh
python3 tools/launcher/server.py --open
```

The launcher starts a local server on `127.0.0.1`, opens the UI in your browser, and keeps all setup state on your machine.

## What it does

- Auto-detects a `Blur` folder placed next to the launcher (repo root, or one folder deeper as extracted from the game ZIP), or asks you to browse for your Blur install folder / `Blur.exe`.
- Finds `msvcr90.dll` (9.0.21022.8) in or beside the game folder, or `vcredist_x86.exe` from the ZIP beside `BLUR/`, and extracts it via `setup.sh`.
- Saves launcher settings in `~/.config/blur-web/config.json` (override with `BLUR_LAUNCHER_CONFIG`).
- Runs the existing `setup.sh` and optional shader-pack builds, with live logs.
- Starts the game through `play.sh --no-open` and opens the game page.

## Notes

- No Blur game files, runtime DLLs, shaders, or generated binaries are bundled or downloaded.
- The launcher binds to localhost only. The game page is only shared on your LAN when you enable **Share page**.
- If the macOS folder picker cannot open, paste the path manually.
- Build logs are written under `.setup/launcher/`.

## macOS note

If macOS blocks the app because it came from the internet, right-click `Blur Launcher.app` and choose **Open** once. The launcher is a local script in this repo, not a signed app.
