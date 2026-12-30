import argparse
import fcntl
import hmac
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import browsers
from config import (
    ROOT,
    auto_detect_game,
    config_dir,
    default_player_name,
    derive_state,
    ensure_config_dir,
    load_config,
    save_config,
    validate_game,
)
from game import GameManager, pick_free_port
from jobs import JobManager, build_addon_cmd, build_play_cmd, build_setup_cmd

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def open_launcher(url):
    cfg, _ = load_config()
    if not browsers.open_url(url, browsers.resolve(cfg["play"]["browser"])["target"]):
        browsers.open_url(url)


def pick_path(kind):
    if sys.platform == "darwin":
        if kind == "dir":
            script = 'POSIX path of (choose folder with prompt "Choose your Blur folder")'
        elif kind == "file":
            script = 'POSIX path of (choose file with prompt "Choose msvcr90.dll or vcredist_x86.exe")'
        else:
            return {"error": "Unknown picker kind."}
        try:
            p = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=300)
        except Exception as e:
            return {"error": f"Could not open file picker: {e}"}
        if p.returncode != 0:
            return {"path": None, "canceled": True}
        return {"path": p.stdout.strip(), "canceled": False}

    if sys.platform.startswith("linux"):
        if kind == "dir":
            cmds = [
                ["zenity", "--file-selection", "--directory", "--title=Choose your Blur folder"],
                ["kdialog", "--getexistingdirectory", os.path.expanduser("~"), "--title", "Choose your Blur folder"],
            ]
        else:
            cmds = [
                ["zenity", "--file-selection", "--title=Choose msvcr90.dll or vcredist_x86.exe"],
                ["kdialog", "--getopenfilename", os.path.expanduser("~"), "*", "--title", "Choose msvcr90.dll or vcredist_x86.exe"],
            ]
        for cmd in cmds:
            if not shutil_which(cmd[0]):
                continue
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
            except Exception:
                continue
            if p.returncode != 0:
                return {"path": None, "canceled": True}
            return {"path": p.stdout.strip(), "canceled": False}
        return {"unsupported": True}

    return {"unsupported": True}


def shutil_which(name):
    return shutil.which(name)


def read_json_body(handler, limit=1024 * 1024):
    length = int(handler.headers.get("Content-Length", "0") or "0")
    if length > limit:
        return None, "Request body too large."
    raw = handler.rfile.read(length) if length else b""
    if not raw:
        return {}, None
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        return None, "Invalid JSON."
    if not isinstance(data, dict):
        return None, "JSON body must be an object."
    return data, None


class LauncherState:
    def __init__(self):
        ensure_config_dir()
        self.cfg, meta = load_config()
        self.config_recovered = bool(meta.get("recovered"))
        self.lock = threading.Lock()
        self.jobs = JobManager(config_dir() / "launcher-logs")
        self.game = GameManager(config_dir() / "launcher-logs")
        # also keep logs in .setup/launcher for easier discovery
        self.jobs.log_dir = ROOT / ".setup" / "launcher"
        self.game.log_dir = ROOT / ".setup" / "launcher"
        self.jobs.log_dir.mkdir(parents=True, exist_ok=True)
        self.game.log_dir.mkdir(parents=True, exist_ok=True)

    def get_cfg(self):
        with self.lock:
            if not self.cfg.get("gamePath"):
                detected = auto_detect_game()
                if detected:
                    self.cfg["gamePath"] = detected
            return json.loads(json.dumps(self.cfg))

    def update_cfg(self, patch):
        with self.lock:
            cfg = json.loads(json.dumps(self.cfg))
            if "gamePath" in patch:
                cfg["gamePath"] = patch["gamePath"]
            if "crtPath" in patch:
                cfg["crtPath"] = patch["crtPath"]
            if isinstance(patch.get("setup"), dict):
                cfg["setup"].update(patch["setup"])
            if isinstance(patch.get("play"), dict):
                cfg["play"].update(patch["play"])
            cfg = save_config(cfg)
            self.cfg = cfg
            return json.loads(json.dumps(self.cfg))

    def save_full(self, cfg):
        with self.lock:
            cfg = save_config(cfg)
            self.cfg = cfg
            return json.loads(json.dumps(self.cfg))

    def state_payload(self):
        cfg = self.get_cfg()
        job = self.jobs.current_snapshot()
        game = self.game.snapshot()
        st = derive_state(cfg, job_state=job, game_state=game, config_recovered=self.config_recovered)
        return st


class LauncherServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, handler, launcher_state, token):
        super().__init__(addr, handler)
        self.launcher = launcher_state
        self.token = token
        self.shutdown_event = threading.Event()


class Handler(BaseHTTPRequestHandler):
    server_version = "BlurLauncher/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        # keep stderr quiet-ish but useful
        sys.stderr.write("[launcher] " + (fmt % args) + "\n")

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        expected = f"http://{host}"
        return origin == expected

    def _cookie_token(self):
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("blur_launcher")
        return morsel.value if morsel else None

    def _authed(self):
        token = self._cookie_token()
        return bool(token) and hmac.compare_digest(token, self.server.token)

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status, text, content_type="text/plain; charset=utf-8", extra_headers=None):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        try:
            data = Path(path).read_bytes()
        except Exception:
            self._send_text(HTTPStatus.NOT_FOUND, "Not found")
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _require_auth(self):
        if not self._authed():
            self._send_text(HTTPStatus.FORBIDDEN, "Open Blur Launcher from the app.")
            return False
        return True

    def _require_auth_api(self):
        if not self._authed():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Not authorized."})
            return False
        if not self._origin_ok():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Bad origin."})
            return False
        return True

    def do_GET(self):
        try:
            self._handle_get()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as e:
            try:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal error."})
            except Exception:
                pass
            sys.stderr.write(f"[launcher] GET error: {e}\n")

    def do_POST(self):
        try:
            self._handle_post()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as e:
            try:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Internal error."})
            except Exception:
                pass
            sys.stderr.write(f"[launcher] POST error: {e}\n")

    def _handle_get(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/":
            token = (qs.get("t") or [None])[0]
            if token and hmac.compare_digest(token, self.server.token):
                self.send_response(HTTPStatus.SEE_OTHER)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", f"blur_launcher={self.server.token}; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
            if not self._authed():
                self._send_text(HTTPStatus.FORBIDDEN, "Open Blur Launcher from the app.")
                return
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return

        if path in STATIC_FILES:
            if not self._require_auth():
                return
            name, ctype = STATIC_FILES[path]
            self._send_file(STATIC_DIR / name, ctype)
            return

        if path == "/api/state":
            if not self._require_auth_api():
                return
            self._send_json(HTTPStatus.OK, self.server.launcher.state_payload())
            return

        if path == "/api/job/events":
            if not self._require_auth_api():
                return
            self._handle_sse()
            return

        if path == "/api/log":
            if not self._require_auth_api():
                return
            name = (qs.get("name") or ["setup"])[0]
            try:
                tail = int((qs.get("tail") or ["200"])[0])
            except Exception:
                tail = 200
            tail = max(1, min(2000, tail))
            allowed = {"setup": "setup.log", "wgsl": "wgsl.log", "shaders": "shaders.log", "chrome": "chrome.log", "game": "game.log"}
            if name not in allowed:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Unknown log name."})
                return
            p = ROOT / ".setup" / "launcher" / allowed[name]
            lines = []
            if p.exists():
                try:
                    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-tail:]
                except Exception:
                    lines = []
            self._send_json(HTTPStatus.OK, {"lines": lines})
            return

        self._send_text(HTTPStatus.NOT_FOUND, "Not found")

    def _handle_post(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if not self._require_auth_api():
            return
        body, err = read_json_body(self)
        if err:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
            return

        if path == "/api/config":
            self._handle_config(body)
            return
        if path == "/api/validate-game":
            self._handle_validate_game(body)
            return
        if path == "/api/pick":
            kind = body.get("kind")
            if kind not in ("dir", "file"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid picker kind."})
                return
            self._send_json(HTTPStatus.OK, pick_path(kind))
            return
        if path == "/api/job/start":
            self._handle_job_start(body)
            return
        if path == "/api/job/cancel":
            snap = self.server.launcher.jobs.cancel()
            self._send_json(HTTPStatus.OK, {"state": self.server.launcher.state_payload(), "job": snap})
            return
        if path == "/api/game/start":
            self._handle_game_start(body)
            return
        if path == "/api/game/open":
            self._handle_game_open()
            return
        if path == "/api/browser/install":
            self._handle_browser_install(body)
            return
        if path == "/api/game/stop":
            self.server.launcher.game.stop()
            self._send_json(HTTPStatus.OK, {"state": self.server.launcher.state_payload()})
            return
        if path == "/api/open":
            target = body.get("target")
            p = None
            if target == "logs":
                p = ROOT / ".setup" / "launcher"
                p.mkdir(parents=True, exist_ok=True)
            elif target == "game":
                st = self.server.launcher.state_payload()
                gd = (st.get("derived") or {}).get("linkedGameDir") or (st.get("config") or {}).get("gamePath")
                if gd:
                    p = Path(gd)
            elif target == "repo":
                p = ROOT
            else:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Unknown open target."})
                return
            if not p or not Path(p).exists():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "That location does not exist yet."})
                return
            browsers.open_url(str(Path(p).resolve()))
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        if path == "/api/quit":
            self._send_json(HTTPStatus.OK, {"ok": True})
            threading.Thread(target=self.server.shutdown_soon, daemon=True).start()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def _handle_config(self, body):
        cfg = self.server.launcher.get_cfg()
        if "gamePath" in body:
            cfg["gamePath"] = body["gamePath"] if isinstance(body["gamePath"], str) else cfg["gamePath"]
        if "crtPath" in body:
            v = body["crtPath"]
            cfg["crtPath"] = v if (v is None or isinstance(v, str)) else cfg["crtPath"]
        if isinstance(body.get("setup"), dict):
            for k, v in body["setup"].items():
                if k in cfg["setup"]:
                    cfg["setup"][k] = v
        if isinstance(body.get("play"), dict):
            for k, v in body["play"].items():
                if k in cfg["play"]:
                    cfg["play"][k] = v
        cfg = self.server.launcher.save_full(cfg)
        self._send_json(HTTPStatus.OK, {"state": self.server.launcher.state_payload(), "config": cfg})

    def _handle_validate_game(self, body):
        path = body.get("path")
        if not isinstance(path, str):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Missing path."})
            return
        crt = body.get("crtPath")
        crt = crt if (crt is None or isinstance(crt, str)) else None
        force = bool(body.get("force")) if isinstance(body.get("force"), bool) else False
        result = validate_game(path, crt_path=crt, force=force)
        self._send_json(HTTPStatus.OK, result)

    def _handle_job_start(self, body):
        kind = body.get("kind")
        if kind not in ("setup", "wgsl", "shaders"):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Unknown job kind."})
            return
        launcher = self.server.launcher
        if launcher.game.running():
            self._send_json(HTTPStatus.CONFLICT, {"error": "Stop the game before running setup."})
            return
        if launcher.jobs.active():
            self._send_json(HTTPStatus.CONFLICT, {"error": "A job is already running.", "job": launcher.jobs.current_snapshot()})
            return

        cfg = launcher.get_cfg()
        if kind == "setup":
            validation = validate_game(cfg.get("gamePath", ""), crt_path=cfg.get("crtPath"), force=bool(cfg.get("setup", {}).get("force")))
            if not validation.get("ok"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Fix the setup issues first.", "blocking": validation.get("blocking", []), "validation": validation})
                return
            # save normalized paths
            cfg["gamePath"] = validation["gamePath"]
            crt = (validation.get("crt") or {}).get("effectivePath")
            if crt:
                cfg["crtPath"] = crt
            launcher.save_full(cfg)
            cmd = build_setup_cmd(cfg, validation)
        else:
            if not (ROOT / "re" / "dump" / "blur_runtime.bin").exists():
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Run Setup first. The game image dump is missing."})
                return
            cmd = build_addon_cmd(kind)

        try:
            job = launcher.jobs.start(kind, cmd)
        except RuntimeError as e:
            self._send_json(HTTPStatus.CONFLICT, {"error": str(e)})
            return
        except Exception as e:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not start job: {e}"})
            return
        self._send_json(HTTPStatus.OK, {"job": job.snapshot(), "state": launcher.state_payload()})

    def _handle_game_start(self, body):
        launcher = self.server.launcher
        if launcher.jobs.active():
            self._send_json(HTTPStatus.CONFLICT, {"error": "Setup is running. Wait for it to finish before starting the game."})
            return
        if launcher.game.running():
            self._send_json(HTTPStatus.CONFLICT, {"error": "The game is already running.", "game": launcher.game.snapshot()})
            return
        cfg = launcher.get_cfg()
        st = derive_state(cfg, job_state=None, game_state=launcher.game.snapshot(), config_recovered=launcher.config_recovered)
        if not st["derived"]["readyToPlay"]:
            reason = st["derived"].get("readyReason") or "The game is not ready yet."
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": reason, "state": st})
            return

        browser = st["browser"]
        if not browser["target"]:
            self._send_json(HTTPStatus.CONFLICT, {"error": "Blur needs Chrome or another Chromium browser.", "needsBrowser": True, "state": st})
            return

        preferred = int(cfg.get("play", {}).get("port", 8765) or 8765)
        port = pick_free_port(preferred)
        cmd, name = build_play_cmd(cfg, port)
        result = launcher.game.start(cmd, name=name, preferred_port=port)
        if not result.get("ok"):
            status = HTTPStatus.CONFLICT if result.get("conflict") else HTTPStatus.INTERNAL_SERVER_ERROR
            self._send_json(status, {"error": result.get("error", "Could not start the game."), "output": result.get("output", []), "game": result.get("game")})
            return
        browsers.wait_for_port(result["port"], alive=launcher.game.running)
        opened = launcher.game.running() and browsers.open_url(result["url"], browser["target"])
        self._send_json(HTTPStatus.OK, {"url": result["url"], "port": result["port"], "opened": opened, "browser": browser["target"]["name"], "warnings": result.get("warnings", []), "game": launcher.game.snapshot(), "state": launcher.state_payload()})

    def _handle_game_open(self):
        launcher = self.server.launcher
        url = launcher.game.snapshot().get("url")
        if not url or not launcher.game.running():
            self._send_json(HTTPStatus.CONFLICT, {"error": "The game is not running."})
            return
        target = browsers.resolve(launcher.get_cfg()["play"]["browser"])["target"]
        if not target:
            self._send_json(HTTPStatus.CONFLICT, {"error": "Blur needs Chrome or another Chromium browser.", "needsBrowser": True})
            return
        if not browsers.open_url(url, target):
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not open {target['name']}. Copy the address into it instead."})
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "browser": target["name"]})

    def _handle_browser_install(self, body):
        method = body.get("method")
        if method == "download":
            if not browsers.open_url(browsers.CHROME_DOWNLOAD_URL):
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not open a browser. Go to {browsers.CHROME_DOWNLOAD_URL} yourself."})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
            return
        if method != "homebrew":
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Unknown install method."})
            return
        brew = browsers.brew_path()
        if not brew:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Homebrew is not installed. Use the Chrome download page instead."})
            return
        launcher = self.server.launcher
        try:
            job = launcher.jobs.start("chrome", browsers.build_install_cmd(brew))
        except RuntimeError as e:
            self._send_json(HTTPStatus.CONFLICT, {"error": str(e)})
            return
        self._send_json(HTTPStatus.OK, {"job": job.snapshot(), "state": launcher.state_payload()})

    def _handle_sse(self):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()

        launcher = self.server.launcher
        last_sent = 0
        job_id = None
        # pick current running job, else last
        job = launcher.jobs.active() or launcher.jobs.last_job()
        if not job:
            self._write_sse({"type": "idle"})
            return

        # snapshot
        job_id = job.id
        self._write_sse({"type": "snapshot", "job": job.snapshot()})
        # replay existing events
        with job.cond:
            events = list(job.events)
        for ev in events:
            self._write_sse(ev)
            last_sent += 1
            if ev.get("type") == "done":
                return

        # follow
        while True:
            with job.cond:
                while len(job.events) <= last_sent and job.state == "running":
                    job.cond.wait(timeout=15)
                    if len(job.events) <= last_sent:
                        # keepalive ping
                        try:
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                        except Exception:
                            return
                # drain
                new_events = list(job.events)[last_sent:]
            for ev in new_events:
                self._write_sse(ev)
                last_sent += 1
                if ev.get("type") == "done":
                    return
            if job.state != "running" and not new_events:
                self._write_sse({"type": "done", "ok": job.state == "done", "exitCode": job.exit_code, "canceled": job.canceled})
                return

    def _write_sse(self, payload):
        data = json.dumps(payload, ensure_ascii=False)
        msg = f"data: {data}\n\n".encode("utf-8")
        self.wfile.write(msg)
        self.wfile.flush()

    # make token accessible
    @property
    def _launcher(self):
        return self.server.launcher


def Handler_setup(server):
    # no-op
    pass


def run():
    parser = argparse.ArgumentParser(description="Blur local launcher")
    parser.add_argument("--open", action="store_true", help="Open the launcher in a browser")
    parser.add_argument("--no-open", action="store_true", help="Do not open browser")
    parser.add_argument("--port", type=int, default=0, help="Bind port (default: random free port)")
    args = parser.parse_args()
    should_open = args.open and not args.no_open

    ensure_config_dir()
    lock_path = config_dir() / "launcher.lock"
    lock_fd = open(lock_path, "a+")
    try:
        fcntl.flock(lock_fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        # already running: try to read port/token
        try:
            lock_fd.seek(0)
            info = json.load(lock_fd)
            url = f"http://127.0.0.1:{info['port']}/?t={info['token']}"
            if should_open:
                open_launcher(url)
            else:
                print(url)
            return 0
        except Exception:
            print("Blur Launcher is already running.", file=sys.stderr)
            return 1

    token = os.environ.get("BLUR_LAUNCHER_TOKEN") or __import__("secrets").token_urlsafe(32)
    launcher = LauncherState()

    server = LauncherServer(("127.0.0.1", args.port), Handler, launcher, token)
    server.launcher_token = lambda: token  # type: ignore[attr-defined]

    def shutdown_soon():
        try:
            launcher.game.stop()
        except Exception:
            pass
        try:
            launcher.jobs.cancel()
        except Exception:
            pass
        def do_shutdown():
            time.sleep(0.2)
            try:
                server.shutdown()
            except Exception:
                pass
        threading.Thread(target=do_shutdown, daemon=True).start()

    server.shutdown_soon = shutdown_soon  # type: ignore[attr-defined]

    port = server.server_address[1]
    lock_fd.seek(0)
    lock_fd.truncate()
    lock_fd.write(json.dumps({"pid": os.getpid(), "port": port, "token": token}))
    lock_fd.flush()
    os.fsync(lock_fd.fileno())
    try:
        os.chmod(lock_path, 0o600)
    except Exception:
        pass

    url = f"http://127.0.0.1:{port}/?t={token}"
    print(f"Blur Launcher: {url}")
    if should_open:
        open_launcher(url)

    def handle_signal(signum, frame):
        threading.Thread(target=shutdown_soon, daemon=True).start()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        shutdown_soon()
    finally:
        try:
            server.server_close()
        except Exception:
            pass
        try:
            lock_fd.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
