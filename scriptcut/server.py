"""Local API. Listens on 127.0.0.1 only. Every request needs the window's key."""
import json
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from . import editor, exporters, project, transcribe
from .paths import web_dir
from .project import Problem

WEB = web_dir()
KEY = secrets.token_urlsafe(18)
PAGE_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
}

show_window = None
pick_media = None
pick_folder = None
last_seen = time.time()
goodbye = 0.0
dropped_path = ""
HISTORIES = {}
PEAKS = {}


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.info = {"id": 0, "kind": "", "state": "idle", "progress": 0, "message": ""}
        self.stop = False

    def start(self, kind, work):
        with self.lock:
            if self.info["state"] == "running":
                raise Problem("Something is already running. Wait for it to finish, or stop it first.")
            self.stop = False
            self.info = {"id": self.info["id"] + 1, "kind": kind, "state": "running", "progress": 0, "message": "Starting"}
        info = self.info

        def progress(part, message):
            info.update(progress=round(float(part), 4), message=message)

        def run():
            try:
                result = work(progress, lambda: self.stop)
                if self.stop:
                    info.update(state="stopped", message="Stopped")
                else:
                    info.update({"state": "done", "progress": 1, **(result or {})})
            except Problem as e:
                info.update(state="failed", message=str(e))
            except Exception as e:
                traceback.print_exc()
                info.update(state="failed", message=f"Something went wrong: {e}")

        threading.Thread(target=run, daemon=True).start()
        return dict(info)


JOB = Job()


def note_drop(path):
    global dropped_path
    dropped_path = path or ""


def history_for(pid):
    if pid not in HISTORIES:
        HISTORIES[pid] = project.History()
    return HISTORIES[pid]


def pack(pid, data):
    derived = editor.derive(data)
    missing = bool(data.get("sourcePath")) and not os.path.isfile(data.get("sourcePath") or "")
    hist = history_for(pid)
    return {
        "id": pid,
        "project": data,
        "keptSegments": derived["keptSegments"],
        "stats": derived["stats"],
        "captions": derived["captions"],
        "missingSource": missing,
        "canUndo": bool(hist.undo),
        "canRedo": bool(hist.redo),
        "mediaUrl": f"/api/media?id={pid}&key={KEY}",
    }


def parse_byte_range(header, size):
    """Return (start, end, is_partial) or None if unsatisfiable. end is inclusive."""
    if size <= 0:
        return None
    if not header:
        return 0, size - 1, False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or (match.group(1) == "" and match.group(2) == ""):
        return None
    start_s, end_s = match.group(1), match.group(2)
    if start_s == "":
        suffix = int(end_s)
        if suffix <= 0:
            return None
        start = max(0, size - suffix)
        end = size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else size - 1
        if start >= size:
            return None
        end = min(end, size - 1)
        if start > end:
            return None
    return start, end, True


def open_source(path):
    path = os.path.abspath(path or "")
    if not os.path.isfile(path):
        raise Problem("That media file isn't there any more.")
    if not project.media_kind(path):
        raise Problem("ScriptCut can open MP4, MOV, WEBM, MKV, MP3, WAV, or M4A files.")
    meta = exporters.probe_media(path)
    if not meta.get("hasAudio"):
        raise Problem("This file has no audio stream. ScriptCut needs speech audio to edit by text.")
    pid, data = project.create(path, {
        "duration": meta.get("duration") or 0,
        "width": meta.get("width") or 0,
        "height": meta.get("height") or 0,
        "rotation": meta.get("rotation") or 0,
        "hasVideo": bool(meta.get("hasVideo")),
        "hasAudio": True,
        "sourceFps": meta.get("fps") or 0,
    })
    HISTORIES[pid] = project.History()
    return pack(pid, data)


def mutate(pid, data, push=True):
    hist = history_for(pid)
    current = project.load(pid)
    if push:
        hist.push(current)
    saved = project.save(pid, data)
    return pack(pid, saved)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, *a):
        pass

    def reply(self, body=b"", kind="application/json", code=200, **headers):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_media(self, path, head=False):
        if not os.path.isfile(path):
            return self.reply({"error": "That file isn't there any more."}, code=404)
        size = os.path.getsize(path)
        parsed = parse_byte_range(self.headers.get("Range", ""), size)
        if parsed is None:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            return
        start, end, partial = parsed
        length = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", exporters.media_type(path))
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head:
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                block = fh.read(min(1 << 18, left))
                if not block:
                    break
                self.wfile.write(block)
                left -= len(block)

    def handle_one(self, method):
        global last_seen
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = unquote(url.path)
        port = self.server.server_address[1]
        self.unread = int(self.headers.get("Content-Length") or 0)
        try:
            if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return self.reply({"error": "Not allowed."}, code=403)
            if method in ("GET", "HEAD") and not path.startswith("/api/"):
                name = os.path.basename(path) or "index.html"
                file = os.path.join(WEB, name)
                ext = os.path.splitext(name)[1]
                if ext not in PAGE_TYPES or not os.path.isfile(file):
                    return self.reply({"error": "Not found."}, code=404)
                with open(file, "rb") as fh:
                    page = fh.read()
                return self.reply(page, PAGE_TYPES[ext])
            if not secrets.compare_digest(self.headers.get("X-Key") or q.get("key", ""), KEY):
                return self.reply({"error": "Not allowed."}, code=403)
            last_seen = time.time()
            if path == "/api/media" and method in ("GET", "HEAD"):
                data = project.load(q.get("id"))
                return self.send_media(data.get("sourcePath") or "", head=(method == "HEAD"))
            action = getattr(self, f"{method.lower()}_{path[5:].replace('-', '_')}", None)
            if method == "HEAD":
                action = action or getattr(self, f"get_{path[5:].replace('-', '_')}", None)
            if not action:
                return self.reply({"error": "Not found."}, code=404)
            action(q)
        except Problem as e:
            self.reply({"error": str(e)}, code=400)
        except (ConnectionError, TimeoutError, BrokenPipeError):
            self.close_connection = True
        except Exception as e:
            traceback.print_exc()
            try:
                self.reply({"error": f"Something went wrong: {e}"}, code=500)
            except OSError:
                self.close_connection = True
        finally:
            if self.unread:
                self.close_connection = True

    def do_GET(self):
        self.handle_one("GET")

    def do_HEAD(self):
        self.handle_one("HEAD")

    def do_POST(self):
        self.handle_one("POST")

    def body(self):
        if self.unread > 20_000_000:
            raise Problem("That's too much data for one request.")
        raw = self.rfile.read(self.unread)
        self.unread = 0
        try:
            out = json.loads(raw or b"{}")
        except ValueError:
            out = None
        if not isinstance(out, dict):
            raise Problem("The app sent something it couldn't read. Close it and open it again.")
        return out

    def get_state(self, q):
        global goodbye
        goodbye = 0
        major, line = 0, ""
        try:
            major, line = exporters.probe_ffmpeg_version()
        except Problem:
            pass
        self.reply({
            "version": __import__("scriptcut").__version__,
            "home": project.HOME,
            "job": JOB.info,
            "settings": project.settings(),
            "projects": project.listing(),
            "ffmpeg": line,
            "ffmpegMajor": major,
            "accepts": ",".join(project.MEDIA_EXT),
        })

    def get_ping(self, q):
        global goodbye
        goodbye = 0
        self.reply({"job": JOB.info})

    def get_job(self, q):
        self.reply(JOB.info)

    def get_dropped(self, q):
        global dropped_path
        path = dropped_path
        dropped_path = ""
        self.reply({"path": path})

    def post_bye(self, q):
        say_goodbye()
        self.reply({})

    def post_show(self, q):
        if show_window:
            show_window()
        self.reply({"shown": bool(show_window)})

    def post_stop(self, q):
        JOB.stop = True
        self.reply({})

    def post_pick(self, q):
        if not pick_media:
            raise Problem("The file window isn't available. Drop a file onto ScriptCut instead.")
        path = pick_media() or ""
        if not path:
            return self.reply({"cancelled": True})
        self.reply(open_source(path))

    def post_open_path(self, q):
        path = str(self.body().get("path") or dropped_path or "")
        self.reply(open_source(path))

    def get_project(self, q):
        pid = q.get("id")
        self.reply(pack(pid, project.load(pid)))

    def post_save(self, q):
        pid = q.get("id")
        data = project.clean({**project.load(pid), **self.body()})
        self.reply(mutate(pid, data, push=False))

    def post_toggle(self, q):
        pid = q.get("id")
        data = project.load(pid)
        token_id = str(self.body().get("tokenId") or "")
        data["tokens"] = editor.toggle_token(data["tokens"], token_id)
        self.reply(mutate(pid, data))

    def post_settings_edit(self, q):
        pid = q.get("id")
        data = project.load(pid)
        incoming = self.body()
        hist = history_for(pid)
        hist.push(data)
        for key in ("padding", "minSilenceSec", "minGapToCutSec", "fps", "fillers",
                    "retakeThreshold", "retakeWindowSec", "detectFillers", "model", "cpuThreads"):
            if key in incoming:
                data[key] = incoming[key]
        data = project.clean(data)
        if "minSilenceSec" in incoming:
            data["tokens"] = editor.apply_silence_status(data["tokens"], data["minSilenceSec"])
        if incoming.get("recomputeFillers"):
            data["tokens"] = editor.apply_fillers(data["tokens"], data["fillers"])
        if incoming.get("recomputeRetakes"):
            data["tokens"] = editor.detect_retakes(data["tokens"], data["retakeThreshold"], data["retakeWindowSec"])
        saved = project.save(pid, data)
        self.reply(pack(pid, saved))

    def post_fillers(self, q):
        pid = q.get("id")
        data = project.load(pid)
        data["tokens"] = editor.apply_fillers(data["tokens"], data["fillers"])
        self.reply(mutate(pid, data))

    def post_retakes(self, q):
        pid = q.get("id")
        data = project.load(pid)
        data["tokens"] = editor.detect_retakes(data["tokens"], data["retakeThreshold"], data["retakeWindowSec"])
        self.reply(mutate(pid, data))

    def post_cut_take(self, q):
        pid = q.get("id")
        data = project.load(pid)
        data["tokens"] = editor.cut_earlier_take(data["tokens"], str(self.body().get("groupId") or ""))
        self.reply(mutate(pid, data))

    def post_keep_take(self, q):
        pid = q.get("id")
        data = project.load(pid)
        data["tokens"] = editor.keep_take(data["tokens"], str(self.body().get("groupId") or ""))
        self.reply(mutate(pid, data))

    def post_undo(self, q):
        pid = q.get("id")
        data = project.load(pid)
        restored, ok = history_for(pid).undo_once(data)
        if ok:
            restored = project.save(pid, restored)
        self.reply(pack(pid, restored if ok else data))

    def post_redo(self, q):
        pid = q.get("id")
        data = project.load(pid)
        restored, ok = history_for(pid).redo_once(data)
        if ok:
            restored = project.save(pid, restored)
        self.reply(pack(pid, restored if ok else data))

    def post_relink(self, q):
        pid = q.get("id")
        path = str(self.body().get("path") or "")
        if not path and pick_media:
            path = pick_media() or ""
        if not path:
            return self.reply({"cancelled": True})
        if not os.path.isfile(path):
            raise Problem("That media file isn't there any more.")
        data = project.load(pid)
        meta = exporters.probe_media(path)
        data.update({
            "sourcePath": os.path.abspath(path),
            "duration": meta.get("duration") or data["duration"],
            "width": meta.get("width") or data["width"],
            "height": meta.get("height") or data["height"],
            "hasVideo": bool(meta.get("hasVideo")),
            "hasAudio": bool(meta.get("hasAudio")),
            "sourceFps": meta.get("fps") or data["sourceFps"],
        })
        self.reply(mutate(pid, data, push=False))

    def get_peaks(self, q):
        pid = q.get("id")
        data = project.load(pid)
        path = data.get("sourcePath") or ""
        buckets = int(q.get("buckets") or 800)
        cache_key = (pid, path, buckets, os.path.getmtime(path) if os.path.isfile(path) else 0)
        if cache_key in PEAKS:
            return self.reply(PEAKS[cache_key])
        if not os.path.isfile(path):
            raise Problem("The source file is missing. Relink it to continue.")
        pcm = exporters.extract_pcm(path)
        peaks = editor.peaks_from_pcm(pcm, buckets)
        rms, hop = editor.rms_hops(pcm)
        payload = {"peaks": peaks, "buckets": buckets, "rms": rms[:: max(1, len(rms) // 2000)], "hopSec": hop}
        PEAKS[cache_key] = payload
        # refine gaps once if tokens exist
        changed = False
        if data.get("tokens") and rms:
            refined = editor.refine_gaps_with_rms(
                data["tokens"], rms, hop, data["duration"], min_silence=data.get("minSilenceSec") or 0.4
            )
            if refined != data["tokens"]:
                data["tokens"] = refined
                project.save(pid, data)
                changed = True
        self.reply({**payload, "tokensChanged": changed})

    def post_transcribe(self, q):
        pid = q.get("id")
        data = project.load(pid)
        if data.get("missingSource") or not os.path.isfile(data.get("sourcePath") or ""):
            raise Problem("The source file is missing. Relink it to continue.")
        if not data.get("hasAudio"):
            raise Problem("This file has no audio stream, so there is nothing to transcribe.")

        def work(progress, cancelled):
            progress(0.02, "Loading model")
            words = transcribe.transcribe_file(
                data["sourcePath"],
                model_name=data.get("model") or "tiny",
                cpu_threads=data.get("cpuThreads"),
                detect_fillers=data.get("detectFillers", True),
                duration=data.get("duration") or 0,
                progress=progress,
                cancelled=cancelled,
            )
            if cancelled():
                return None
            current = project.load(pid)
            if current.get("tokens"):
                history_for(pid).push(current)
            current["tokens"] = transcribe.words_to_tokens(words, current.get("duration") or 0, current)
            project.save(pid, current)
            return {"message": "Transcript ready", "words": len(words)}

        self.reply(JOB.start("transcribe", work))

    def post_export(self, q):
        pid = q.get("id")
        body = self.body()
        kinds = body.get("kinds") or ["mp4", "srt"]
        data = project.load(pid)
        source = data.get("sourcePath") or ""
        if not os.path.isfile(source):
            raise Problem("The source file is missing. Relink it to continue.")
        derived = editor.derive(data)
        kept = derived["keptSegments"]
        folder = project.settings().get("saveTo") or project.folder(pid)
        if project.settings().get("saveTo"):
            project.check_folder(folder)
        os.makedirs(folder, exist_ok=True)
        stem = data.get("name") or "scriptcut"

        def work(progress, cancelled):
            written = []
            meta = {
                "filename": os.path.basename(source),
                "sourcePath": source,
                "duration": data.get("duration") or 0,
                "fps": data.get("fps") or "30",
                "hasVideo": data.get("hasVideo"),
                "hasAudio": data.get("hasAudio"),
                "width": data.get("width") or 0,
                "height": data.get("height") or 0,
                "name": data.get("name") or stem,
            }
            if "mp4" in kinds or "wav" in kinds:
                if not data.get("hasAudio"):
                    raise Problem("This file has no audio stream, so ScriptCut can't export a cut.")
                ext = ".mp4" if data.get("hasVideo") else ".m4a"
                dest = exporters.unique_path(folder, stem + "_cut", ext)
                exporters.export_media(source, dest, kept, meta, progress, cancelled)
                written.append(dest)
            progress(0.92, "Writing captions and timelines")
            captions = derived["captions"]
            mapping = {
                "srt": (".srt", lambda: exporters.build_srt(captions)),
                "vtt": (".vtt", lambda: exporters.build_vtt(captions)),
                "xml": (".xml", lambda: exporters.build_xmeml(kept, meta)),
                "fcpxml": (".fcpxml", lambda: exporters.build_fcpxml(kept, meta)),
                "json": (".json", lambda: exporters.build_json_cutlist(kept, data.get("duration") or 0)),
            }
            for kind, (ext, builder) in mapping.items():
                if kind in kinds:
                    dest = exporters.unique_path(folder, stem + "_cut", ext)
                    with open(dest, "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(builder())
                    written.append(dest)
            progress(1, "Exported")
            return {"files": written, "folder": folder, "message": "Exported"}

        self.reply(JOB.start("export", work))

    def post_save_folder(self, q):
        body = self.body()
        if body.get("reset"):
            return self.reply(project.change_settings(saveTo=""))
        if not pick_folder:
            raise Problem("The folder window isn't available.")
        path = pick_folder("Choose where exports are saved")
        if path:
            project.check_folder(path)
            project.change_settings(saveTo=path)
        self.reply(project.settings())

    def post_open(self, q):
        folder = str(self.body().get("folder") or project.HOME)
        path = str(self.body().get("path") or "")
        target = path if path and os.path.exists(path) else folder
        if hasattr(os, "startfile") and os.path.exists(target):
            if path and os.path.isfile(path):
                import subprocess
                subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                os.startfile(target)
        self.reply({})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, address):
        if not isinstance(sys.exception(), (ConnectionError, BrokenPipeError, TimeoutError)):
            super().handle_error(request, address)


def start():
    httpd = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/?key={KEY}"


def say_goodbye():
    global goodbye
    goodbye = time.time()


def wait_until_closed():
    global last_seen
    last_seen = time.time() + 60
    while True:
        time.sleep(1)
        now = time.time()
        gone = (goodbye and now - goodbye > 6) or now - last_seen > 180
        if gone and JOB.info["state"] != "running":
            return
