import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

CHROME_DOWNLOAD_URL = "https://www.google.com/chrome/"

# Order is the automatic preference.
CATALOG = [
    {"id": "chrome", "name": "Google Chrome", "app": "Google Chrome.app",
     "cmds": ["google-chrome", "google-chrome-stable", "com.google.Chrome"]},
    {"id": "edge", "name": "Microsoft Edge", "app": "Microsoft Edge.app",
     "cmds": ["microsoft-edge", "microsoft-edge-stable", "com.microsoft.Edge"]},
    {"id": "chrome-beta", "name": "Google Chrome Beta", "app": "Google Chrome Beta.app",
     "cmds": ["google-chrome-beta"]},
    {"id": "brave", "name": "Brave", "app": "Brave Browser.app",
     "cmds": ["brave-browser", "brave", "com.brave.Browser"]},
    {"id": "chromium", "name": "Chromium", "app": "Chromium.app",
     "cmds": ["chromium", "chromium-browser", "org.chromium.Chromium"]},
    {"id": "vivaldi", "name": "Vivaldi", "app": "Vivaldi.app",
     "cmds": ["vivaldi", "vivaldi-stable", "com.vivaldi.Vivaldi"]},
    {"id": "arc", "name": "Arc", "app": "Arc.app", "cmds": []},
    {"id": "chrome-dev", "name": "Google Chrome Dev", "app": "Google Chrome Dev.app",
     "cmds": ["google-chrome-unstable"]},
    {"id": "chrome-canary", "name": "Google Chrome Canary", "app": "Google Chrome Canary.app",
     "cmds": ["google-chrome-canary"]},
]
CHOICES = {"auto", "system"} | {b["id"] for b in CATALOG}

APP_DIRS = [Path("/Applications"), Path.home() / "Applications"]
FLATPAK_BIN_DIRS = [
    Path("/var/lib/flatpak/exports/bin"),
    Path.home() / ".local/share/flatpak/exports/bin",
]
BREW_PATHS = ["/opt/homebrew/bin/brew", "/usr/local/bin/brew"]

DEFAULT_TTL = 30
_default_cache = {"at": None, "value": None}
_default_lock = threading.Lock()


def _locate(entry):
    if sys.platform == "darwin":
        for base in APP_DIRS:
            app = base / entry["app"]
            if (app / "Contents" / "Info.plist").is_file():
                return str(app)
        return None
    for cmd in entry["cmds"]:
        found = shutil.which(cmd)
        if found:
            return found
        for base in FLATPAK_BIN_DIRS:
            if os.access(base / cmd, os.X_OK):
                return str(base / cmd)
    return None


def installed():
    out = []
    for entry in CATALOG:
        path = _locate(entry)
        if path:
            out.append({"id": entry["id"], "name": entry["name"], "path": path})
    return out


def _query_default():
    if sys.platform == "darwin":
        script = (
            'ObjC.import("AppKit"); $.NSWorkspace.sharedWorkspace'
            '.URLForApplicationToOpenURL($.NSURL.URLWithString("https://example.com")).path.js'
        )
        cmd = ["osascript", "-l", "JavaScript", "-e", script]
    else:
        cmd = ["xdg-settings", "get", "default-web-browser"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.SubprocessError):
        return None
    value = p.stdout.strip()
    if p.returncode != 0 or not value:
        return None
    name = os.path.basename(value)
    for suffix in (".app", ".desktop"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    for entry in CATALOG:
        if name == entry["app"][: -len(".app")] or name in entry["cmds"]:
            return {"name": entry["name"], "supported": True}
    return {"name": name, "supported": False}


def system_default():
    """The OS default browser as {name, supported}, or None if the OS does not say."""
    with _default_lock:
        now = time.monotonic()
        if _default_cache["at"] is None or now - _default_cache["at"] > DEFAULT_TTL:
            _default_cache.update(at=now, value=_query_default())
        return _default_cache["value"]


def brew_path():
    if sys.platform != "darwin":
        return None
    for p in BREW_PATHS:
        if os.access(p, os.X_OK):
            return p
    return shutil.which("brew")


def build_install_cmd(brew):
    return [brew, "install", "--cask", "google-chrome"]


def resolve(choice):
    """Decide where the game page opens. target is None when no supported browser is available."""
    found = installed()
    warning = None
    target = None
    if choice == "system":
        default = system_default()
        target = {"id": "system", "name": default["name"] if default else "your default browser", "path": None}
        if default and not default["supported"]:
            warning = f"{default['name']} is not supported. Blur may show a blank page or run badly; use Chrome or another Chromium browser."
    else:
        by_id = {b["id"]: b for b in found}
        if choice in by_id:
            target = by_id[choice]
        elif found:
            target = found[0]
        if choice != "auto" and choice not in by_id:
            wanted = next((b["name"] for b in CATALOG if b["id"] == choice), choice)
            warning = f"{wanted} is no longer installed." + (f" Using {target['name']} instead." if target else "")
    return {"choice": choice, "installed": found, "target": target, "warning": warning}


def state(choice):
    out = resolve(choice)
    out["systemDefault"] = system_default()
    out["downloadUrl"] = CHROME_DOWNLOAD_URL
    out["canBrewInstall"] = brew_path() is not None
    return out


def open_url(url, target=None):
    """Open url in target, or in the system default when target has no path. Returns False if it could not be started."""
    path = (target or {}).get("path")
    if sys.platform == "darwin":
        cmd = ["open", "-a", path, url] if path else ["open", url]
        try:
            return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        subprocess.Popen([path or "xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def wait_for_port(port, timeout=20, alive=lambda: True):
    """play.sh prints the page URL before the host listens, so wait or the browser shows a connection error."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and alive():
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False
