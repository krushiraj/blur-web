import json
import os
import re
import signal
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from config import ROOT, sanitize_name, default_player_name

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
STAGE_RE = re.compile(r"^==>\s+(?:(\d+)/9\s+)?(.+?)\s*$")
URL_RE = re.compile(r"(https?://127\.0\.0\.1:\d+/[^\s\"']*)")


def strip_ansi(s):
    return ANSI_RE.sub("", s)


def parse_stage_line(line):
    m = STAGE_RE.match(line.strip())
    if not m:
        return None
    step = int(m.group(1)) if m.group(1) else None
    title = m.group(2).strip()
    return {"step": step, "total": 9, "title": title}


def build_setup_cmd(cfg, validation):
    cmd = [str(ROOT / "setup.sh"), validation["exePath"]]
    crt = (validation.get("crt") or {}).get("effectivePath")
    if crt:
        cmd += ["--crt", crt]
    cmd += ["--yes"] if cfg.get("setup", {}).get("installDeps", True) else ["--skip-deps"]
    if cfg.get("setup", {}).get("webgpu"):
        cmd += ["--webgpu"]
    elif cfg.get("setup", {}).get("shaders"):
        cmd += ["--shaders"]
    if cfg.get("setup", {}).get("interpOnly"):
        cmd += ["--interp-only"]
    if cfg.get("setup", {}).get("force"):
        cmd += ["--force"]
    jobs = cfg.get("setup", {}).get("jobs")
    if jobs:
        cmd += ["--jobs", str(int(jobs))]
    return cmd


def build_addon_cmd(kind):
    if kind == "wgsl":
        return [str(ROOT / "tools" / "build_wgsl_pack.sh")]
    if kind == "shaders":
        return [str(ROOT / "tools" / "build_shader_cache.sh")]
    raise ValueError(f"unknown addon kind: {kind}")


def build_play_cmd(cfg, port):
    cmd = [str(ROOT / "play.sh"), "--port", str(int(port)), "--no-open"]
    play = cfg.get("play", {})
    if play.get("renderer") == "webgl2":
        cmd += ["--webgl2"]
    if play.get("hud"):
        cmd += ["--hud"]
    if play.get("lan"):
        cmd += ["--lan"]
    if play.get("share"):
        cmd += ["--share"]
    name = sanitize_name(play.get("playerName", "")) or default_player_name()
    cmd += ["--name", name]
    return cmd, name


class Job:
    def __init__(self, kind, cmd):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.cmd = list(cmd)
        self.state = "running"
        self.exit_code = None
        self.started_at = time.time()
        self.ended_at = None
        self.stage = None
        self.error = None
        self.proc = None
        self.canceled = False
        self.events = deque(maxlen=4000)
        self.cond = threading.Condition()
        self._done_event = None

    def snapshot(self):
        return {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "exitCode": self.exit_code,
            "startedAt": self.started_at,
            "endedAt": self.ended_at,
            "stage": self.stage,
            "error": self.error,
            "canceled": self.canceled,
            "cmd": self.cmd,
        }

    def append(self, event):
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def done_snapshot(self):
        return {"type": "done", "ok": self.state == "done", "exitCode": self.exit_code, "canceled": self.canceled, "error": self.error}


class JobManager:
    def __init__(self, log_dir):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.current = None
        self.last = None

    def active(self):
        with self.lock:
            if self.current and self.current.state == "running":
                return self.current
            return None

    def current_snapshot(self):
        with self.lock:
            job = self.current if self.current and self.current.state == "running" else None
            return job.snapshot() if job else None

    def last_snapshot(self):
        with self.lock:
            return self.last.snapshot() if self.last else None

    def last_job(self):
        with self.lock:
            return self.last

    def start(self, kind, cmd):
        with self.lock:
            if self.current and self.current.state == "running":
                raise RuntimeError("A job is already running.")
            job = Job(kind, cmd)
            self.current = job
            self.last = job
        self._spawn(job)
        return job

    def _spawn(self, job):
        log_path = self.log_dir / f"{job.kind}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "w", encoding="utf-8", errors="replace")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        try:
            proc = subprocess.Popen(
                job.cmd,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except Exception as e:
            log_file.write(f"error: failed to start command: {e}\n")
            log_file.close()
            job.state = "failed"
            job.exit_code = -1
            job.ended_at = time.time()
            job.error = str(e)
            job.append({"type": "log", "line": f"error: failed to start command: {e}", "source": "launcher"})
            job.append(job.done_snapshot())
            return

        job.proc = proc
        job.append({"type": "log", "line": f"$ {' '.join(job.cmd)}", "source": "launcher"})

        def reader():
            try:
                assert proc.stdout is not None
                for raw in proc.stdout:
                    line = strip_ansi(raw.rstrip("\r\n"))[:600]
                    if line == "":
                        # keep empty lines? skip to reduce noise
                        pass
                    stage = parse_stage_line(line)
                    if stage:
                        job.stage = stage
                        job.append({"type": "stage", **stage})
                    try:
                        log_file.write(line + "\n")
                        log_file.flush()
                    except Exception:
                        pass
                    if line != "":
                        job.append({"type": "log", "line": line, "source": job.kind})
                proc.wait()
            finally:
                try:
                    if proc.stdout:
                        proc.stdout.close()
                except Exception:
                    pass
                try:
                    log_file.flush()
                    log_file.close()
                except Exception:
                    pass
                code = proc.returncode
                job.exit_code = code
                job.ended_at = time.time()
                if job.canceled:
                    job.state = "canceled"
                elif code == 0:
                    job.state = "done"
                else:
                    job.state = "failed"
                    job.error = f"Exited with code {code}"
                job.append(job.done_snapshot())

        t = threading.Thread(target=reader, name=f"job-reader-{job.kind}", daemon=True)
        t.start()

        if job.kind == "setup":
            tailer = LogTailer(job, self.log_dir)
            tailer.start()

    def cancel(self):
        with self.lock:
            job = self.current if self.current and self.current.state == "running" else None
        if not job or not job.proc:
            return None
        job.canceled = True
        job.append({"type": "log", "line": "Stopping setup...", "source": "launcher"})
        try:
            os.killpg(os.getpgid(job.proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            return job.snapshot()
        except Exception as e:
            job.append({"type": "log", "line": f"Could not stop process group cleanly: {e}", "source": "launcher"})
        def kill_later():
            try:
                job.proc.wait(timeout=4)
            except Exception:
                try:
                    os.killpg(os.getpgid(job.proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        threading.Thread(target=kill_later, daemon=True).start()
        return job.snapshot()


class LogTailer:
    WATCH = [
        ".setup/vkd3d-configure.log",
        ".setup/vkd3d-build.log",
        ".setup/boot-build.log",
        ".setup/dump-msv.log",
        ".setup/dump-exe.log",
        ".setup/lift.log",
        ".setup/lift-extra.log",
        ".setup/compile.log",
        ".setup/link.log",
        ".setup/naga-build.log",
    ]

    def __init__(self, job, log_dir):
        self.job = job
        self.log_dir = Path(log_dir)
        self._offsets = {}
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self.run, name=f"log-tail-{self.job.id}", daemon=True).start()

    def run(self):
        while not self._stop.is_set():
            if self.job.state != "running":
                break
            for rel in self.WATCH:
                path = ROOT / rel
                self._tail_file(path)
            self._stop.wait(1.0)
        # final pass
        for rel in self.WATCH:
            self._tail_file(ROOT / rel)

    def _tail_file(self, path):
        try:
            st = path.stat()
        except FileNotFoundError:
            self._offsets.pop(str(path), None)
            return
        except Exception:
            return
        key = str(path)
        state = self._offsets.get(key)
        inode = getattr(st, "st_ino", None)
        if state is None or state.get("inode") != inode or st.st_size < state.get("offset", 0):
            state = {"inode": inode, "offset": 0}
        if st.st_size == state["offset"]:
            self._offsets[key] = state
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                f.seek(state["offset"])
                chunk = f.read()
                state["offset"] = f.tell()
        except Exception:
            return
        self._offsets[key] = state
        if not chunk:
            return
        lines = chunk.splitlines()[-20:]
        src = path.name
        for line in lines:
            line = strip_ansi(line)[:600]
            if not line:
                continue
            self.job.append({"type": "log", "line": line, "source": src})

    def stop(self):
        self._stop.set()
