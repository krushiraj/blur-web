import hashlib
import json
import os
import pwd
import re
import shutil
import subprocess
import tempfile
import time
from copy import deepcopy
from pathlib import Path

import browsers

ROOT = Path(__file__).resolve().parents[2]

BLUR_SHA256 = "7ef92b57bfd8741cf3de44225e3586c99d7365d7e212b86b3229fbb7d99deee9"
CRT_SHA256 = "ed0170d3de86da33e02bfa1605eec8ff6010583481b1c530843867c1939d2185"
EXPECTED_MOVIES = 31


def default_config():
    return {
        "version": 1,
        "gamePath": "",
        "crtPath": None,
        "setup": {
            "webgpu": True,
            "shaders": False,
            "interpOnly": False,
            "installDeps": True,
            "force": False,
            "jobs": None,
        },
        "play": {
            "playerName": "",
            "renderer": "webgpu",
            "browser": "auto",
            "port": 8765,
            "hud": False,
            "lan": False,
            "share": False,
        },
    }


def config_path():
    override = os.environ.get("BLUR_LAUNCHER_CONFIG")
    if override:
        return Path(os.path.expanduser(override))
    base = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(os.path.expanduser(base)) if base else Path.home() / ".config"
    return base_path / "blur-web" / "config.json"


def config_dir():
    return config_path().parent


def ensure_config_dir():
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _is_bool(v):
    return isinstance(v, bool)


def sanitize_name(s):
    if not isinstance(s, str):
        s = "" if s is None else str(s)
    s = "".join(ch for ch in s if ch.isalnum() or ch in " _-")
    s = s[:15].strip()
    return s


def default_player_name():
    name = ""
    try:
        pw = pwd.getpwuid(os.getuid())
        gecos = (pw.pw_gecos or "").split(",")[0]
        name = gecos.strip().split()[0] if gecos.strip() else ""
        if not name:
            name = pw.pw_name or ""
    except Exception:
        name = os.environ.get("USER", "")
    name = sanitize_name(name)
    return name or "player"


def _clean_str(v, default=""):
    if not isinstance(v, str):
        return default
    return v.strip()


def _clean_optional_str(v):
    if v is None:
        return None
    if not isinstance(v, str):
        return None
    v = v.strip()
    return v if v else None


def _clean_int(v, default, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int):
        return default
    if v < lo or v > hi:
        return max(lo, min(hi, v))
    return v


def sanitize_config(raw):
    cfg = default_config()
    if not isinstance(raw, dict):
        return cfg

    cfg["version"] = 1
    cfg["gamePath"] = _clean_str(raw.get("gamePath"), "")
    cfg["crtPath"] = _clean_optional_str(raw.get("crtPath"))

    setup = raw.get("setup")
    if isinstance(setup, dict):
        for key in ("webgpu", "shaders", "interpOnly", "installDeps", "force"):
            if _is_bool(setup.get(key)):
                cfg["setup"][key] = setup[key]
        jobs = setup.get("jobs")
        if jobs is None:
            cfg["setup"]["jobs"] = None
        else:
            cfg["setup"]["jobs"] = _clean_int(jobs, None, 1, 256)

    play = raw.get("play")
    if isinstance(play, dict):
        if isinstance(play.get("playerName"), str):
            cfg["play"]["playerName"] = sanitize_name(play["playerName"])
        renderer = play.get("renderer")
        if renderer in ("webgpu", "webgl2"):
            cfg["play"]["renderer"] = renderer
        if isinstance(play.get("browser"), str) and play["browser"] in browsers.CHOICES:
            cfg["play"]["browser"] = play["browser"]
        cfg["play"]["port"] = _clean_int(play.get("port"), 8765, 1024, 65535)
        for key in ("hud", "lan", "share"):
            if _is_bool(play.get(key)):
                cfg["play"][key] = play[key]
    return cfg


def load_config():
    path = config_path()
    meta = {"recovered": False, "recovery_path": None}
    if not path.exists():
        cfg = default_config()
        _prefill_from_setup(cfg)
        return cfg, meta
    try:
        raw = json.loads(path.read_text())
        if not isinstance(raw, dict):
            raise ValueError("config must be a JSON object")
        cfg = sanitize_config(raw)
        _prefill_from_setup(cfg)
        return cfg, meta
    except Exception:
        backup = path.with_name(f"config.json.corrupt-{int(time.time())}")
        try:
            ensure_config_dir()
            path.replace(backup)
            meta["recovered"] = True
            meta["recovery_path"] = str(backup)
        except Exception:
            meta["recovered"] = True
        cfg = default_config()
        _prefill_from_setup(cfg)
        return cfg, meta


def auto_detect_game(root=None):
    root = Path(root) if root is not None else ROOT
    skip = {"port", "tools", "docs", "re", "third_party"}
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return None
    top = [root] + [p for p in entries if p.is_dir() and not p.name.startswith(".")]
    search_dirs = list(top)
    for d in top[1:]:
        if d.name.lower() in skip:
            continue
        try:
            search_dirs.extend(p for p in sorted(d.iterdir(), key=lambda p: p.name.lower()) if p.is_dir() and not p.name.startswith("."))
        except OSError:
            continue
    for d in search_dirs:
        try:
            for child in sorted(d.iterdir(), key=lambda p: p.name.lower()):
                if child.is_file() and child.name.lower() == "blur.exe":
                    return str(d.resolve())
        except OSError:
            continue
    return None


def _prefill_from_setup(cfg):
    if cfg.get("gamePath"):
        return
    game_path_file = ROOT / ".setup" / "game.path"
    try:
        if game_path_file.exists():
            exe = Path(game_path_file.read_text().strip())
            if exe.exists():
                cfg["gamePath"] = str(exe.parent)
                return
    except Exception:
        pass
    detected = auto_detect_game()
    if detected:
        cfg["gamePath"] = detected


def save_config(cfg):
    ensure_config_dir()
    path = config_path()
    clean = sanitize_config(cfg)
    data = json.dumps(clean, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-config-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except Exception:
            pass
    return clean


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_blur_exe_in_dir(dir_path):
    direct = dir_path / "Blur.exe"
    if direct.is_file():
        return direct
    # case-insensitive top-level common names
    try:
        for child in sorted(dir_path.iterdir()):
            if child.is_file() and child.name.lower() == "blur.exe":
                return child
    except Exception:
        return None
    candidates = []
    try:
        for base, dirs, files in os.walk(dir_path):
            base_path = Path(base)
            depth = len(base_path.relative_to(dir_path).parts)
            if depth > 3:
                dirs[:] = []
                continue
            for name in files:
                if name.lower() == "blur.exe":
                    p = base_path / name
                    candidates.append(p)
    except Exception:
        return None
    candidates.sort(key=lambda p: (len(p.relative_to(dir_path).parts), str(p).lower()))
    return candidates[0] if candidates else None


def _ci_dir(base, name):
    direct = base / name
    if direct.is_dir():
        return direct
    try:
        for entry in base.iterdir():
            if entry.is_dir() and entry.name.lower() == name.lower():
                return entry
    except OSError:
        pass
    return None


def _count_movies(game_dir):
    ui = _ci_dir(game_dir, "UI")
    movies = _ci_dir(ui, "movies") if ui else None
    if not movies:
        return 0
    try:
        return sum(1 for p in movies.iterdir() if p.is_file() and p.name.lower().endswith(".bik"))
    except OSError:
        return 0


def resolve_game(path_str):
    raw = (path_str or "").strip()
    if not raw:
        return {"ok": False, "error": "Choose your Blur game folder."}
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        return {"ok": False, "error": "Use an absolute path."}
    if not p.exists():
        return {"ok": False, "error": "That path does not exist."}

    exe = None
    game_dir = None
    if p.is_file():
        if p.name.lower() != "blur.exe":
            return {"ok": False, "error": "Choose the Blur game folder or the Blur.exe file."}
        exe = p
        game_dir = p.parent
    elif p.is_dir():
        exe = _find_blur_exe_in_dir(p)
        if not exe:
            return {"ok": False, "error": "No Blur.exe found in this folder."}
        game_dir = p
    else:
        return {"ok": False, "error": "Choose a Blur folder or Blur.exe file."}

    try:
        exe_sha = sha256_file(exe)
    except Exception as e:
        return {"ok": False, "error": f"Could not read Blur.exe: {e}"}

    return {
        "ok": True,
        "gamePath": str(game_dir.resolve()),
        "exePath": str(exe.resolve()),
        "exeSha256": exe_sha,
        "expectedSha256": BLUR_SHA256,
        "hashMatches": exe_sha == BLUR_SHA256,
        "cachePresent": (game_dir / "cache").is_dir(),
        "movieCount": _count_movies(game_dir),
    }


def _find_vcredist(game_dir):
    candidates = []
    try:
        for base, dirs, files in os.walk(game_dir):
            base_path = Path(base)
            depth = len(base_path.relative_to(game_dir).parts)
            if depth > 3:
                dirs[:] = []
                continue
            for name in files:
                if name.lower() == "vcredist_x86.exe":
                    candidates.append(base_path / name)
    except Exception:
        return None
    candidates.sort(key=lambda p: (len(p.relative_to(game_dir).parts), str(p).lower()))
    return candidates[0] if candidates else None


def resolve_crt(game_dir, crt_arg=None, force=False):
    result = {
        "effectivePath": None,
        "source": None,
        "kind": None,
        "hashMatches": None,
        "warnings": [],
        "error": None,
    }
    game_dir = Path(game_dir)

    def consider(path, source):
        path = Path(path)
        if not path.exists() or not path.is_file():
            return False
        name = path.name.lower()
        if name == "msvcr90.dll":
            try:
                h = sha256_file(path)
            except Exception as e:
                result["warnings"].append(f"Could not read {path}: {e}")
                return False
            if h == CRT_SHA256:
                result.update({"effectivePath": str(path.resolve()), "source": source, "kind": "dll", "hashMatches": True})
                return True
            if force:
                result.update({"effectivePath": str(path.resolve()), "source": source, "kind": "dll", "hashMatches": False})
                result["warnings"].append(f"Using {path} with a different msvcr90.dll hash (--force).")
                return True
            result["warnings"].append(f"Found msvcr90.dll at {path} but its version does not match the expected one; skipped.")
            return False
        if name == "vcredist_x86.exe":
            result.update({"effectivePath": str(path.resolve()), "source": source, "kind": "redist", "hashMatches": None})
            return True
        result["error"] = "Choose msvcr90.dll or vcredist_x86.exe."
        return False

    if crt_arg:
        p = Path(os.path.expanduser(str(crt_arg).strip()))
        if not p.exists() or not p.is_file():
            result["error"] = "The selected runtime file does not exist."
            return result
        name = p.name.lower()
        if name not in ("msvcr90.dll", "vcredist_x86.exe"):
            result["error"] = "Choose msvcr90.dll or vcredist_x86.exe."
            return result
        if consider(p, "user"):
            return result
        # if explicit user dll was wrong version and not forced, fall through to autodetect with warning

    for candidate, source in (
        (game_dir / "msvcr90.dll", "game-dir"),
        (game_dir.parent / "msvcr90.dll", "parent"),
        (game_dir.parent / "vcredist_x86.exe", "parent"),
    ):
        if candidate.exists() and candidate.is_file() and consider(candidate, source):
            return result

    vcredist = _find_vcredist(game_dir)
    if vcredist and consider(vcredist, "game-vcredist"):
        return result

    return result


def validate_game(path, crt_path=None, force=False):
    game = resolve_game(path)
    if not game.get("ok"):
        return {
            "ok": False,
            "gamePath": None,
            "exePath": None,
            "exeSha256": None,
            "expectedSha256": BLUR_SHA256,
            "hashMatches": False,
            "cachePresent": False,
            "movieCount": 0,
            "expectedMovies": EXPECTED_MOVIES,
            "crt": {"effectivePath": None, "source": None, "kind": None, "hashMatches": None, "warnings": [], "error": None},
            "blocking": [game.get("error", "Invalid game path.")],
            "warnings": [],
        }

    crt = resolve_crt(game["gamePath"], crt_arg=crt_path, force=force)
    blocking = []
    warnings = []

    if not game["hashMatches"]:
        msg = f"Unsupported Blur.exe build (hash {game['exeSha256'][:16]}… does not match expected {BLUR_SHA256[:16]}…)."
        if force:
            warnings.append(msg + " Continuing because --force is enabled.")
        else:
            blocking.append(msg + " Use the retail PC build, or enable Advanced → Allow unsupported version.")
    if not game["cachePresent"]:
        warnings.append("No cache/ folder next to Blur.exe; check this is the complete install.")
    if game["movieCount"] < EXPECTED_MOVIES:
        warnings.append(
            f"Only {game['movieCount']}/{EXPECTED_MOVIES} Bink cinematics found in UI/movies; videos and demos will not play. "
            "Re-extract the full game ZIP (UI/movies/*.bik is about 1.1 GB)."
        )

    if crt.get("error"):
        blocking.append(crt["error"])
    warnings.extend(crt.get("warnings", []))

    if not crt.get("effectivePath"):
        blocking.append(
            "msvcr90.dll (VC++ 2008, 9.0.21022.8) not found. Put msvcr90.dll or vcredist_x86.exe in your Blur folder, or choose it."
        )

    return {
        "ok": len(blocking) == 0,
        "gamePath": game["gamePath"],
        "exePath": game["exePath"],
        "exeSha256": game["exeSha256"],
        "expectedSha256": BLUR_SHA256,
        "hashMatches": game["hashMatches"],
        "cachePresent": game["cachePresent"],
        "movieCount": game["movieCount"],
        "expectedMovies": EXPECTED_MOVIES,
        "crt": crt,
        "blocking": blocking,
        "warnings": warnings,
    }


def read_linked_game_dir():
    p = ROOT / ".setup" / "game.path"
    try:
        if p.exists():
            exe = Path(p.read_text().strip())
            if exe.name:
                return str(exe.parent)
    except Exception:
        return None
    return None


def runtime_state():
    blurrt = ROOT / "port" / "harness" / "blurrt"
    mode_file = ROOT / ".setup" / "mode"
    mode = "missing"
    try:
        if mode_file.exists():
            mode = (mode_file.read_text().strip() or "missing")
    except Exception:
        mode = "missing"
    setup_done = (ROOT / ".setup" / "setup.done").exists()
    return {
        "blurrt": blurrt.exists() and os.access(blurrt, os.X_OK),
        "mode": mode,
        "setupDone": setup_done,
    }


def addon_state():
    return {
        "wgslpack": (ROOT / "port" / "harness" / "web" / "blur.wgslpack.gz").exists(),
        "shadercache": (ROOT / "port" / "harness" / "web" / "shaders.bin").exists(),
        "runtimeDump": (ROOT / "re" / "dump" / "blur_runtime.bin").exists(),
    }


def derive_state(cfg, job_state=None, game_state=None, config_recovered=False):
    job_active = bool(job_state and job_state.get("state") == "running")
    game_running = bool(game_state and game_state.get("running"))
    linked = read_linked_game_dir()
    rt = runtime_state()
    addons = addon_state()
    linked_exe = (ROOT / "game" / "extracted" / "BLUR" / "Blur.exe").exists()
    warnings = []

    cfg_game = (cfg.get("gamePath") or "").strip()
    game_path_changed = False
    resolved_cfg_dir = None
    if cfg_game:
        try:
            resolved_cfg_dir = str(Path(os.path.expanduser(cfg_game)).resolve())
        except Exception:
            resolved_cfg_dir = None
    if cfg_game and linked:
        try:
            game_path_changed = str(Path(cfg_game).resolve()) != str(Path(linked).resolve())
        except Exception:
            game_path_changed = cfg_game != linked

    auto_detected = auto_detect_game()
    auto_detected_game = bool(
        cfg_game and auto_detected
        and resolved_cfg_dir and str(Path(auto_detected).resolve()) == resolved_cfg_dir
    )

    if not cfg_game:
        warnings.append("Unzip your Blur game ZIP next to the launcher (repo root) to auto-pick it, or choose it in Setup.")
    if not linked_exe:
        warnings.append("Setup has not linked the game files yet.")
    if rt["mode"] == "interp":
        warnings.append("Interpreter-only build: gameplay will be a slideshow.")
    if game_path_changed:
        warnings.append("Game folder changed since the last setup; run Setup again.")
    if cfg.get("play", {}).get("renderer") == "webgpu" and not addons["wgslpack"]:
        warnings.append("WebGPU shader pack is not built; the game page will fall back to WebGL2.")
    if (cfg.get("setup", {}).get("shaders") or cfg.get("setup", {}).get("webgpu")) and not addons["shadercache"]:
        if not cfg.get("setup", {}).get("interpOnly"):
            warnings.append("Shader cache is not built; shaders are translated live.")
    if config_recovered:
        warnings.append("Saved config was unreadable and was reset (a backup was kept).")

    ready = linked_exe and rt["blurrt"] and not job_active
    ready_reason = ""
    if job_active:
        ready_reason = "Setup is running."
    elif not rt["blurrt"] or not linked_exe:
        ready_reason = "Run Setup first."

    return {
        "os": os.uname().sysname if hasattr(os, "uname") else os.name,
        "arch": os.uname().machine if hasattr(os, "uname") else "",
        "repoRoot": str(ROOT),
        "config": cfg,
        "configRecovered": config_recovered,
        "defaults": {"playerName": default_player_name()},
        "derived": {
            "linkedGameDir": linked,
            "autoDetectedGame": auto_detected_game,
            "gameDir": resolved_cfg_dir or (cfg_game or None),
            "exeFound": linked_exe,
            "runtime": rt,
            "addons": addons,
            "readyToPlay": ready,
            "readyReason": ready_reason,
            "gamePathChanged": game_path_changed,
        },
        "warnings": warnings,
        "browser": browsers.state(cfg.get("play", {}).get("browser", "auto")),
        "job": job_state,
        "game": game_state or {"running": False, "url": None, "port": None, "startedAt": None, "exitCode": None},
    }
