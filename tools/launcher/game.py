import os
import re
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

from config import ROOT
from jobs import URL_RE, strip_ansi

PORT_RE = re.compile(r":(\d+)(?:/|$)")


def pick_free_port(preferred=8765):
    preferred = int(preferred)
    for offset in range(0, 31):
        port = preferred + offset
        if port < 1024 or port > 65535:
            continue
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            s.close()
            return port
        except OSError:
            try:
                s.close()
            except Exception:
                pass
    return preferred


class GameManager:
    def __init__(self, log_dir):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.proc = None
        self.state = {
            "running": False,
            "url": None,
            "port": None,
            "startedAt": None,
            "exitCode": None,
            "stopped": False,
            "pid": None,
            "warnings": [],
            "error": None,
        }

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def running(self):
        with self.lock:
            return bool(self.state.get("running")) and self.proc is not None and self.proc.poll() is None

    def start(self, cmd, name, preferred_port):
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                return {"ok": False, "conflict": True, "error": "The game is already running.", "game": dict(self.state)}

        # write player name for consistency
        try:
            name_file = ROOT / "port" / "harness" / ".playername"
            name_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = name_file.with_suffix(".tmp")
            tmp.write_text(name)
            os.replace(tmp, name_file)
        except Exception:
            pass

        log_path = self.log_dir / "game.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "w", encoding="utf-8", errors="replace")
        env = os.environ.copy()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except Exception as e:
            log_file.write(f"error: failed to start game: {e}\n")
            log_file.close()
            return {"ok": False, "error": f"Could not start the game: {e}", "output": [str(e)]}

        started_at = time.time()
        with self.lock:
            self.proc = proc
            self.state = {
                "running": True,
                "url": None,
                "port": preferred_port,
                "startedAt": started_at,
                "exitCode": None,
                "stopped": False,
                "pid": proc.pid,
                "warnings": [],
                "error": None,
            }

        result = {"url": None, "warnings": [], "output": []}
        ready = threading.Event()
        output_lock = threading.Lock()

        def reader():
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    line = strip_ansi(raw.rstrip("\r\n"))
                    try:
                        log_file.write(line + "\n")
                        log_file.flush()
                    except Exception:
                        pass
                    with output_lock:
                        result["output"].append(line)
                        if len(result["output"]) > 200:
                            result["output"] = result["output"][-200:]
                    lower = line.lower()
                    if line.startswith("note:") or "warning" in lower or "slideshow" in lower:
                        # keep only notable lines
                        if line not in result["warnings"]:
                            result["warnings"].append(line)
                    m = URL_RE.search(line)
                    if m and not result["url"]:
                        result["url"] = m.group(1)
                        with self.lock:
                            self.state["url"] = result["url"]
                            self.state["warnings"] = list(result["warnings"])
                        ready.set()
                proc.wait()
            finally:
                try:
                    if proc.stdout:
                        proc.stdout.close()
                except Exception:
                    pass
                try:
                    log_file.close()
                except Exception:
                    pass
                code = proc.returncode
                with self.lock:
                    self.state["running"] = False
                    self.state["exitCode"] = code
                    if not result["url"] and code not in (0, None):
                        # keep error
                        pass
                    if result["warnings"]:
                        self.state["warnings"] = list(result["warnings"])
                    if code != 0 and not result["url"]:
                        self.state["error"] = f"Game process exited with code {code} before the page was ready."
                ready.set()

        threading.Thread(target=reader, name="game-reader", daemon=True).start()

        # wait for URL or early exit
        deadline = time.time() + 30
        while time.time() < deadline:
            if ready.wait(timeout=0.2):
                # could be either URL found or process exited
                pass
            if result["url"]:
                actual_port = preferred_port
                pm = PORT_RE.search(result["url"])
                if pm:
                    try:
                        actual_port = int(pm.group(1))
                    except Exception:
                        actual_port = preferred_port
                with self.lock:
                    self.state["warnings"] = list(result["warnings"])
                    self.state["port"] = actual_port
                return {"ok": True, "url": result["url"], "port": actual_port, "warnings": list(result["warnings"]), "game": self.snapshot()}
            if proc.poll() is not None:
                with output_lock:
                    tail = list(result["output"][-20:])
                return {"ok": False, "error": "The game exited before the page was ready.", "output": tail, "game": self.snapshot()}
        # timeout
        self.stop()
        with output_lock:
            tail = list(result["output"][-20:])
        return {"ok": False, "error": "Timed out waiting for the game page URL.", "output": tail, "game": self.snapshot()}

    def stop(self):
        with self.lock:
            proc = self.proc
        if not proc:
            return self.snapshot()
        if proc.poll() is None:
            with self.lock:
                self.state["stopped"] = True
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except ProcessLookupError:
                pass
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                proc.wait(timeout=4)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
        with self.lock:
            if self.proc is proc:
                self.state["running"] = False
                if self.state.get("exitCode") is None:
                    self.state["exitCode"] = proc.returncode
        return self.snapshot()
