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

The launcher starts a local server on `127.0.0.1`, opens the UI in the browser it will use for the game, and keeps all setup state on your machine.

## What it does

- Auto-detects a `Blur` folder placed next to the launcher (repo root, or one folder deeper as extracted from the game ZIP), or asks you to browse for your Blur install folder / `Blur.exe`.
- Finds `msvcr90.dll` (9.0.21022.8) in or beside the game folder, or `vcredist_x86.exe` from the ZIP beside `BLUR/`, and extracts it via `setup.sh`.
- Saves launcher settings in `~/.config/blur-web/config.json` (override with `BLUR_LAUNCHER_CONFIG`).
- Runs the existing `setup.sh` and optional shader-pack builds, with live logs.
- Starts the game through `play.sh --no-open` and opens the game page in Chrome or another Chromium browser.

## Browser

Blur needs a Chromium based browser. The launcher looks for these, in this order: Chrome, Edge, Chrome Beta, Brave, Chromium, Vivaldi, Arc, Chrome Dev, Chrome Canary. On macOS it checks `/Applications` and `~/Applications`; on Linux it checks `PATH` and Flatpak exports.

- **Settings > Browser** picks a specific one, or your system default. You get a warning if the default is not supported (Safari, Firefox).
- If none is installed, Play opens a "get chrome" screen that can open the official download page or, on macOS with Homebrew, run `brew install --cask google-chrome` after you confirm. Nothing is downloaded or installed without a click.

## Look

The menu follows the glass card menu of the game. It is drawn with original CSS and SVG in `static/`, using system fonts. Do not add logos, fonts, screenshots or other assets from the game.

## Troubleshooting cinematics (videos / demos)

Cinematics are the 31 `.bik` files in `UI/movies` of your Blur copy; they are decoded at runtime by FFmpeg (`libavformat`/`libavcodec`, installed by `setup.sh`) and are not bundled here. The Setup validation card shows how many were found. If the game UI renders but intro movies, career videos, or demos are blank or skipped:

- Make sure `UI/movies/*.bik` is present next to `Blur.exe` (the full game ZIP contains about 1.1 GB of movies). Re-extract the ZIP if that folder is missing.
- Check that `BINK_FAKE` is not set in the environment (`unset BINK_FAKE`); it replaces real movies with a dummy player.
- Run `BLUR_BINKLOG=1 ./play.sh` to log `BinkOpen` results (look for `[binkhle] ... -> FAIL` or `missing`).
- Confirm FFmpeg supports Bink: `ffmpeg -hide_banner -decoders | grep bink` and `pkg-config --modversion libavformat libavcodec`.

## Notes

- No Blur game files, runtime DLLs, shaders, or generated binaries are bundled or downloaded.
- The launcher binds to localhost only. The game page is only shared on your LAN when you enable **Share page**.
- If the macOS folder picker cannot open, paste the path manually.
- Build logs are written under `.setup/launcher/`.

## macOS note

If macOS blocks the app because it came from the internet, right-click `Blur Launcher.app` and choose **Open** once. The launcher is a local script in this repo, not a signed app.
