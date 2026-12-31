"""Projects, settings, undo/redo, and the ScriptCut home folder.

HOME lives under the user profile, not Videos or Documents: Windows ransomware
protection often blocks new apps from writing there.
"""
import copy
import json
import os
import re
import threading
import time

HOME = os.environ.get("SCRIPTCUT_HOME") or os.path.join(os.path.expanduser("~"), "ScriptCut")

VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg")
MEDIA_EXT = VIDEO_EXT + AUDIO_EXT

FPS_CHOICES = ("23.976", "24", "25", "29.97", "30", "50", "60")
MODEL_CHOICES = ("tiny", "base", "small")
DEFAULT_FILLERS = ["um", "uh", "hmm", "mm", "er", "ah", "uhh", "umm", "erm", "like", "you know"]

DEFAULTS = {
    "name": "Untitled",
    "sourcePath": "",
    "duration": 0.0,
    "width": 0,
    "height": 0,
    "rotation": 0,
    "hasVideo": False,
    "hasAudio": False,
    "sourceFps": 0.0,
    "fps": "30",
    "padding": {"preMs": 80, "postMs": 120},
    "minSilenceSec": 0.40,
    "minGapToCutSec": 0.12,
    "fillers": list(DEFAULT_FILLERS),
    "retakeThreshold": 0.82,
    "retakeWindowSec": 8.0,
    "detectFillers": True,
    "model": "tiny",
    "cpuThreads": 1,
    "tokens": [],
}


class Problem(Exception):
    """Something the person can fix. The message is shown as-is."""


def default_cpu_threads():
    n = os.cpu_count() or 2
    return max(1, n - 1)


DEFAULTS["cpuThreads"] = default_cpu_threads()


def media_kind(path):
    ext = os.path.splitext(path or "")[1].lower()
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    return ""


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:50] or "clip"


def folder(pid):
    if not re.fullmatch(r"[a-z0-9-]{1,60}", pid or ""):
        raise Problem("That project name isn't valid.")
    path = os.path.join(HOME, pid)
    if not os.path.isfile(os.path.join(path, "project.json")):
        raise Problem("That project's folder can't be found. It may have been moved or deleted.")
    return path


def write(path, data):
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    for attempt in range(20):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


_changing = threading.RLock()


def _num(val, default, low, high):
    try:
        val = float(val)
    except (TypeError, ValueError):
        return default
    if val != val:
        return default
    return min(high, max(low, val))


def clean_token(raw, index):
    raw = raw if isinstance(raw, dict) else {}
    kind = "gap" if raw.get("kind") == "gap" else "word"
    start = _num(raw.get("start"), 0, 0, 36000)
    end = _num(raw.get("end"), start, 0, 36000)
    if end < start:
        end = start
    status = raw.get("status") if raw.get("status") in ("keep", "cut") else "keep"
    reason = raw.get("reason") if raw.get("reason") in ("manual", "filler", "silence", "retake") else None
    group = raw.get("retakeGroupId")
    group = str(group)[:40] if group else None
    token = {
        "id": str(raw.get("id") or (f"g{index}" if kind == "gap" else f"w{index}"))[:40],
        "start": start,
        "end": end,
        "status": status,
        "reason": reason,
        "retakeGroupId": group,
    }
    if kind == "gap":
        token["kind"] = "gap"
        token["duration"] = max(0.0, end - start)
        token["text"] = ""
    else:
        token["text"] = str(raw.get("text") or "")[:200]
        token["prob"] = _num(raw.get("prob"), 0, 0, 1)
    return token


def clean(raw):
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    out["name"] = str(raw.get("name") or DEFAULTS["name"]).strip()[:80] or "Untitled"
    out["sourcePath"] = str(raw.get("sourcePath") or "")[:1000]
    out["duration"] = _num(raw.get("duration"), 0, 0, 36000)
    out["width"] = int(_num(raw.get("width"), 0, 0, 16384))
    out["height"] = int(_num(raw.get("height"), 0, 0, 16384))
    out["rotation"] = int(_num(raw.get("rotation"), 0, -360, 360))
    out["hasVideo"] = bool(raw.get("hasVideo"))
    out["hasAudio"] = bool(raw.get("hasAudio"))
    out["sourceFps"] = _num(raw.get("sourceFps"), 0, 0, 240)
    fps = str(raw.get("fps") or "")
    if fps not in FPS_CHOICES:
        fps = nearest_fps(out["sourceFps"]) if out["sourceFps"] else "30"
    out["fps"] = fps
    pad = raw.get("padding") if isinstance(raw.get("padding"), dict) else {}
    out["padding"] = {
        "preMs": int(_num(pad.get("preMs"), 80, 0, 2000)),
        "postMs": int(_num(pad.get("postMs"), 120, 0, 2000)),
    }
    out["minSilenceSec"] = _num(raw.get("minSilenceSec"), 0.40, 0.05, 10)
    out["minGapToCutSec"] = _num(raw.get("minGapToCutSec"), 0.12, 0, 5)
    fillers = raw.get("fillers")
    if isinstance(fillers, str):
        fillers = [p.strip() for p in fillers.split(",") if p.strip()]
    if not isinstance(fillers, list):
        fillers = list(DEFAULT_FILLERS)
    cleaned = []
    for item in fillers:
        text = re.sub(r"\s+", " ", str(item).strip().lower())[:40]
        if text and text not in cleaned:
            cleaned.append(text)
    out["fillers"] = cleaned[:80] or list(DEFAULT_FILLERS)
    out["retakeThreshold"] = _num(raw.get("retakeThreshold"), 0.82, 0.5, 0.99)
    out["retakeWindowSec"] = _num(raw.get("retakeWindowSec"), 8.0, 1, 60)
    out["detectFillers"] = bool(raw.get("detectFillers", True))
    model = str(raw.get("model") or "tiny")
    out["model"] = model if model in MODEL_CHOICES else "tiny"
    out["cpuThreads"] = int(_num(raw.get("cpuThreads"), default_cpu_threads(), 1, 64))
    tokens = raw.get("tokens") if isinstance(raw.get("tokens"), list) else []
    out["tokens"] = [clean_token(t, i) for i, t in enumerate(tokens[:20000]) if isinstance(t, dict)]
    return out


def nearest_fps(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "30"
    table = [("23.976", 24000 / 1001), ("24", 24), ("25", 25), ("29.97", 30000 / 1001),
             ("30", 30), ("50", 50), ("60", 60)]
    best = min(table, key=lambda item: abs(item[1] - value))
    return best[0]


def settings():
    try:
        with open(os.path.join(HOME, "settings.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        raw = {}
    raw = raw if isinstance(raw, dict) else {}
    model = raw.get("model") if raw.get("model") in MODEL_CHOICES else "tiny"
    save_to = raw.get("saveTo") if isinstance(raw.get("saveTo"), str) else ""
    threads = int(_num(raw.get("cpuThreads"), default_cpu_threads(), 1, 64))
    fillers = raw.get("fillers") if isinstance(raw.get("fillers"), list) else list(DEFAULT_FILLERS)
    return {
        "model": model,
        "cpuThreads": threads,
        "saveTo": save_to,
        "fillers": [str(x)[:40] for x in fillers][:80] or list(DEFAULT_FILLERS),
        "detectFillers": bool(raw.get("detectFillers", True)),
    }


def change_settings(**new):
    with _changing:
        write(os.path.join(HOME, "settings.json"), {**settings(), **new})
    return settings()


def check_folder(path):
    test = os.path.join(path, f"scriptcut-test-{os.getpid()}.tmp")
    try:
        with open(test, "wb") as fh:
            fh.write(b"test")
        os.remove(test)
    except OSError:
        raise Problem(
            f"Windows won't let ScriptCut save in {path}. Folders like Videos, Documents and Desktop are often "
            "blocked by ransomware protection. Choose another folder, or allow ScriptCut in Windows Security."
        )


def create(source_path, meta):
    source_path = os.path.abspath(source_path)
    if not os.path.isfile(source_path):
        raise Problem("That media file isn't there any more.")
    if not media_kind(source_path):
        raise Problem("ScriptCut can open MP4, MOV, WEBM, MKV, MP3, WAV, or M4A files.")
    name = os.path.splitext(os.path.basename(source_path))[0]
    data = clean({
        **DEFAULTS,
        **settings(),
        **(meta or {}),
        "name": name,
        "sourcePath": source_path,
        "tokens": [],
        "cpuThreads": settings()["cpuThreads"],
        "model": settings()["model"],
        "fillers": settings()["fillers"],
        "detectFillers": settings()["detectFillers"],
    })
    if data["sourceFps"]:
        data["fps"] = nearest_fps(data["sourceFps"])
    base = pid = slug(name)
    n = 2
    while os.path.exists(os.path.join(HOME, pid)):
        pid = f"{base}-{n}"
        n += 1
    os.makedirs(os.path.join(HOME, pid), exist_ok=True)
    write(os.path.join(HOME, pid, "project.json"), data)
    return pid, data


def load(pid):
    path = os.path.join(folder(pid), "project.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return clean(json.load(fh))
    except ValueError:
        raise Problem(f"The project file is damaged and can't be read: {path}")


def save(pid, data):
    data = clean(data)
    write(os.path.join(folder(pid), "project.json"), data)
    return data


def listing():
    out = []
    if os.path.isdir(HOME):
        for pid in os.listdir(HOME):
            path = os.path.join(HOME, pid, "project.json")
            if os.path.isfile(path) and re.fullmatch(r"[a-z0-9-]{1,60}", pid):
                try:
                    data = load(pid)
                except Problem:
                    continue
                out.append({
                    "id": pid,
                    "name": data["name"],
                    "changed": os.path.getmtime(path),
                    "sourcePath": data["sourcePath"],
                })
    return sorted(out, key=lambda p: -p["changed"])


class History:
    """Undo/redo snapshots of tokens + edit settings."""

    def __init__(self, cap=100):
        self.cap = cap
        self.undo = []
        self.redo = []

    def snapshot(self, data):
        return {
            "tokens": copy.deepcopy(data.get("tokens") or []),
            "padding": copy.deepcopy(data.get("padding") or {}),
            "minSilenceSec": data.get("minSilenceSec"),
            "minGapToCutSec": data.get("minGapToCutSec"),
            "fps": data.get("fps"),
            "fillers": list(data.get("fillers") or []),
            "retakeThreshold": data.get("retakeThreshold"),
            "retakeWindowSec": data.get("retakeWindowSec"),
            "detectFillers": data.get("detectFillers"),
        }

    def push(self, data):
        self.undo.append(self.snapshot(data))
        if len(self.undo) > self.cap:
            self.undo.pop(0)
        self.redo.clear()

    def apply(self, data, snap):
        data = dict(data)
        data.update(copy.deepcopy(snap))
        return clean(data)

    def undo_once(self, data):
        if not self.undo:
            return data, False
        self.redo.append(self.snapshot(data))
        return self.apply(data, self.undo.pop()), True

    def redo_once(self, data):
        if not self.redo:
            return data, False
        self.undo.append(self.snapshot(data))
        return self.apply(data, self.redo.pop()), True
