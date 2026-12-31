"""FFmpeg probe/export, re-timed captions, XMEML, FCPXML, and JSON cut-lists."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse

from . import editor
from .project import Problem

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
}

_FFMPEG = None
_FFMPEG_MAJOR = None
_FFMPEG_LINE = ""


def media_type(path):
    ext = os.path.splitext(path or "")[1].lower()
    return MEDIA_TYPES.get(ext, "application/octet-stream")


def find_ffmpeg():
    global _FFMPEG
    if _FFMPEG and os.path.isfile(_FFMPEG):
        return _FFMPEG
    exe = shutil.which("ffmpeg")
    if not exe:
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            exe = None
    if not exe or not os.path.isfile(exe):
        exe = _frozen_ffmpeg()
    if exe and os.path.isfile(exe):
        _FFMPEG = exe
        return exe
    return None


def _frozen_ffmpeg():
    """Find the imageio-ffmpeg binary inside a PyInstaller onedir bundle."""
    import sys
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(meipass)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        roots.extend([os.path.join(exe_dir, "_internal"), exe_dir])
    for root in roots:
        folder = os.path.join(root, "imageio_ffmpeg", "binaries")
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.lower().startswith("ffmpeg") and name.lower().endswith(".exe"):
                path = os.path.join(folder, name)
                if os.path.isfile(path):
                    return path
    return None


def find_ffprobe():
    return shutil.which("ffprobe")


def probe_ffmpeg_version(exe=None):
    """Return (major, first_line). Cached after the first successful probe."""
    global _FFMPEG_MAJOR, _FFMPEG_LINE
    if _FFMPEG_MAJOR is not None and exe in (None, _FFMPEG):
        return _FFMPEG_MAJOR, _FFMPEG_LINE
    exe = exe or find_ffmpeg()
    if not exe:
        raise Problem(
            "FFmpeg is missing. Install it, then open ScriptCut again.\n\n"
            "Windows: winget install FFmpeg\n"
            "Or download a build from https://ffmpeg.org and add ffmpeg.exe to PATH."
        )
    try:
        proc = subprocess.run(
            [exe, "-version"], capture_output=True, text=True, timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem(f"FFmpeg couldn't start ({e}). Reinstall FFmpeg and try again.")
    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    major = parse_ffmpeg_major(text)
    _FFMPEG_MAJOR = major
    _FFMPEG_LINE = line
    return major, line


def parse_ffmpeg_major(text):
    match = re.search(r"ffmpeg version\s+n?(\d+)", str(text or ""), re.I)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d+)\.\d+", str(text or ""))
    return int(match.group(1)) if match else 0


def filter_complex_args(major, script_path):
    """FFmpeg 7+ reads the graph with -/filter_complex. 6.x and older use -filter_complex_script."""
    if int(major or 0) >= 7:
        return ["-/filter_complex", script_path]
    return ["-filter_complex_script", script_path]


def write_filter_script(path, graph):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(graph)
        if not graph.endswith("\n"):
            fh.write("\n")


def parse_ffmpeg_stderr(text):
    """Parse duration, size, fps, rotation, and stream presence from `ffmpeg -i` stderr."""
    text = str(text or "")
    info = {
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "rotation": 0,
        "hasVideo": False,
        "hasAudio": False,
    }
    dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if dur:
        info["duration"] = int(dur.group(1)) * 3600 + int(dur.group(2)) * 60 + float(dur.group(3))
    if re.search(r"Stream #.*Video:", text):
        info["hasVideo"] = True
        size = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", text)
        if size:
            info["width"] = int(size.group(1))
            info["height"] = int(size.group(2))
        fps = re.search(r"([\d.]+)\s*fps", text)
        tbr = re.search(r"([\d.]+)\s*tbr", text)
        raw = fps.group(1) if fps else (tbr.group(1) if tbr else "")
        try:
            info["fps"] = float(raw) if raw else 0.0
        except ValueError:
            info["fps"] = 0.0
        if abs(info["fps"] - 23.98) < 0.02 or abs(info["fps"] - 23.976) < 0.01:
            info["fps"] = 24000 / 1001
        elif abs(info["fps"] - 29.97) < 0.02:
            info["fps"] = 30000 / 1001
    if re.search(r"Stream #.*Audio:", text):
        info["hasAudio"] = True
    rot = re.search(r"rotate\s*:\s*(-?\d+)", text, re.I)
    disp = re.search(r"rotation of\s*(-?[\d.]+)\s*degrees", text, re.I)
    if rot:
        info["rotation"] = int(rot.group(1))
    elif disp:
        info["rotation"] = int(round(float(disp.group(1))))
    if info["rotation"] in (90, -90, 270, -270) and info["width"] and info["height"]:
        info["width"], info["height"] = info["height"], info["width"]
    return info


def probe_media(path):
    if not os.path.isfile(path):
        raise Problem("That media file isn't there any more.")
    ffprobe = find_ffprobe()
    if ffprobe:
        try:
            return _probe_ffprobe(ffprobe, path)
        except Exception:
            pass
    exe = find_ffmpeg()
    if not exe:
        raise Problem("FFmpeg is missing, so ScriptCut can't read that file.")
    proc = subprocess.run(
        [exe, "-hide_banner", "-i", path],
        capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW,
    )
    info = parse_ffmpeg_stderr((proc.stderr or "") + "\n" + (proc.stdout or ""))
    if info["duration"] <= 0 and not info["hasVideo"] and not info["hasAudio"]:
        raise Problem("ScriptCut couldn't read that media file. Try MP4, MOV, WEBM, MKV, MP3, WAV, or M4A.")
    return info


def _probe_ffprobe(ffprobe, path):
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
        capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW,
    )
    data = json.loads(proc.stdout or "{}")
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "rotation": 0, "hasVideo": False, "hasAudio": False}
    try:
        info["duration"] = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        info["duration"] = 0.0
    for stream in data.get("streams") or []:
        kind = stream.get("codec_type")
        if kind == "video" and not info["hasVideo"]:
            info["hasVideo"] = True
            info["width"] = int(stream.get("width") or 0)
            info["height"] = int(stream.get("height") or 0)
            rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
            if isinstance(rate, str) and "/" in rate:
                a, b = rate.split("/", 1)
                try:
                    info["fps"] = float(a) / float(b) if float(b) else 0.0
                except ValueError:
                    info["fps"] = 0.0
            tags = stream.get("tags") or {}
            try:
                info["rotation"] = int(float(tags.get("rotate") or 0))
            except (TypeError, ValueError):
                info["rotation"] = 0
            for side in stream.get("side_data_list") or []:
                if "rotation" in side:
                    try:
                        info["rotation"] = int(round(float(side["rotation"])))
                    except (TypeError, ValueError):
                        pass
        elif kind == "audio":
            info["hasAudio"] = True
    if info["rotation"] in (90, -90, 270, -270) and info["width"] and info["height"]:
        info["width"], info["height"] = info["height"], info["width"]
    return info


def extract_pcm(path, sample_rate=8000):
    exe = find_ffmpeg()
    if not exe:
        raise Problem("FFmpeg is missing, so ScriptCut can't read the audio.")
    proc = subprocess.run(
        [exe, "-hide_banner", "-v", "error", "-i", path, "-ac", "1", "-ar", str(sample_rate),
         "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"],
        capture_output=True, timeout=600, creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 and not proc.stdout:
        err = (proc.stderr or b"").decode("utf-8", "replace").strip() or "FFmpeg couldn't decode the audio."
        raise Problem(err)
    return proc.stdout or b""


def escape_xml(value):
    return (str(value if value is not None else "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&apos;"))


def encode_path_url(raw_path):
    path = str(raw_path or "").replace("\\", "/")
    path = re.sub(r"^file://", "", path, flags=re.I)
    if re.match(r"^localhost/", path, re.I):
        path = path[len("localhost"):]
    if re.match(r"^[A-Za-z]:/", path):
        path = "/" + path
    if not path.startswith("/"):
        path = "/" + path
    encoded = urllib.parse.quote(path, safe="/:")
    encoded = encoded.replace("&", "%26").replace("#", "%23").replace("?", "%3F")
    return "file://localhost" + encoded


def pad2(n):
    n = abs(int(n))
    return f"{n:02d}"


def frames_to_timecode(frames, info):
    frames = max(0, int(round(frames or 0)))
    tb = info["timebase"] or 30
    sep = ";" if info["dropFrame"] else ":"
    if info["dropFrame"] and tb == 30:
        drop = 2
        frames_per_min = tb * 60 - drop
        frames_per_10 = tb * 60 * 10 - drop * 9
        d = frames // frames_per_10
        m = frames % frames_per_10
        if m > drop:
            frames += drop * 9 * d + drop * ((m - drop) // frames_per_min)
        else:
            frames += drop * 9 * d
    ff = frames % tb
    ss = (frames // tb) % 60
    mm = (frames // (tb * 60)) % 60
    hh = frames // (tb * 3600)
    return f"{pad2(hh)}:{pad2(mm)}:{pad2(ss)}{sep}{pad2(ff)}"


def rational_time(frames, info):
    frames = int(round(frames or 0))
    if info["ntsc"] and info["timebase"] == 30:
        return f"{frames * 1001}/30000s"
    if info["ntsc"] and info["timebase"] == 24:
        return f"{frames * 1001}/24000s"
    return f"{frames}/{info['timebase']}s"


def exportable_kept(kept):
    return [k for k in (kept or []) if k and k.get("endFrame", 0) > k.get("startFrame", 0)]


def sequence_duration_frames(kept):
    return sum(k["endFrame"] - k["startFrame"] for k in exportable_kept(kept))


def _rate_xml(info, indent):
    return (
        f"{indent}<rate>\n"
        f"{indent}  <timebase>{info['timebase']}</timebase>\n"
        f"{indent}  <ntsc>{'TRUE' if info['ntsc'] else 'FALSE'}</ntsc>\n"
        f"{indent}</rate>"
    )


def build_xmeml(kept, meta):
    meta = meta or {}
    info = editor.fps_info(meta.get("fps") or "30")
    clips = exportable_kept(kept)
    filename = meta.get("filename") or "media.mp4"
    media_path = meta.get("sourcePath") or filename
    pathurl = encode_path_url(media_path)
    is_video = bool(meta.get("hasVideo", True))
    duration = float(meta.get("duration") or 0)
    file_frames = max(1, round(duration * info["fps"])) if duration > 0 else 0
    seq_frames = sequence_duration_frames(clips)
    display = "DF" if info["dropFrame"] else "NDF"
    width = int(meta.get("width") or 1920) or 1920
    height = int(meta.get("height") or 1080) or 1080
    xml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE xmeml>",
        '<xmeml version="5">',
        "  <sequence>",
        f"    <name>{escape_xml(meta.get('name') or filename + ' cuts')}</name>",
        f"    <duration>{seq_frames}</duration>",
        _rate_xml(info, "    "),
        "    <timecode>",
        _rate_xml(info, "      "),
        f"      <string>{frames_to_timecode(0, info)}</string>",
        "      <frame>0</frame>",
        f"      <displayformat>{display}</displayformat>",
        "    </timecode>",
        "    <media>",
    ]

    def file_xml(full):
        if not full:
            return '              <file id="file-1"/>'
        lines = [
            '              <file id="file-1">',
            f"                <name>{escape_xml(filename)}</name>",
            f"                <pathurl>{escape_xml(pathurl)}</pathurl>",
            _rate_xml(info, "                "),
            f"                <duration>{file_frames}</duration>",
            "                <media>",
        ]
        if is_video:
            lines += [
                "                  <video>",
                "                    <samplecharacteristics>",
                _rate_xml(info, "                      "),
                f"                      <width>{width}</width>",
                f"                      <height>{height}</height>",
                "                    </samplecharacteristics>",
                "                  </video>",
            ]
        lines += [
            "                  <audio>",
            "                    <samplecharacteristics>",
            "                      <depth>16</depth>",
            "                      <samplerate>48000</samplerate>",
            "                    </samplecharacteristics>",
            "                    <channelcount>2</channelcount>",
            "                  </audio>",
            "                </media>",
            "              </file>",
        ]
        return "\n".join(lines)

    def clip_xml(kind, index, clip, rec_start, include_file):
        dur = clip["endFrame"] - clip["startFrame"]
        lines = [
            f'            <clipitem id="{kind}-{index + 1}">',
            f"              <name>{escape_xml(filename + ' [' + str(index + 1) + ']')}</name>",
            f"              <duration>{file_frames}</duration>",
            _rate_xml(info, "              "),
            f"              <start>{rec_start}</start>",
            f"              <end>{rec_start + dur}</end>",
            f"              <in>{clip['startFrame']}</in>",
            f"              <out>{clip['endFrame']}</out>",
            file_xml(include_file),
        ]
        if kind == "audio":
            lines += [
                "              <sourcetrack>",
                "                <mediatype>audio</mediatype>",
                "                <trackindex>1</trackindex>",
                "              </sourcetrack>",
            ]
        if is_video:
            lines += [
                "              <link>",
                f"                <linkclipref>video-{index + 1}</linkclipref>",
                "                <mediatype>video</mediatype>",
                "                <trackindex>1</trackindex>",
                f"                <clipindex>{index + 1}</clipindex>",
                "              </link>",
                "              <link>",
                f"                <linkclipref>audio-{index + 1}</linkclipref>",
                "                <mediatype>audio</mediatype>",
                "                <trackindex>1</trackindex>",
                f"                <clipindex>{index + 1}</clipindex>",
                "              </link>",
            ]
        lines.append("            </clipitem>")
        return "\n".join(lines)

    if is_video:
        xml += [
            "      <video>",
            "        <format>",
            "          <samplecharacteristics>",
            _rate_xml(info, "            "),
            f"            <width>{width}</width>",
            f"            <height>{height}</height>",
            "          </samplecharacteristics>",
            "        </format>",
            "        <track>",
        ]
        rec = 0
        for i, clip in enumerate(clips):
            xml.append(clip_xml("video", i, clip, rec, i == 0))
            rec += clip["endFrame"] - clip["startFrame"]
        xml += ["        </track>", "      </video>"]

    xml += ["      <audio>", "        <track>"]
    rec = 0
    for i, clip in enumerate(clips):
        xml.append(clip_xml("audio", i, clip, rec, (not is_video) and i == 0))
        rec += clip["endFrame"] - clip["startFrame"]
    xml += ["        </track>", "      </audio>", "    </media>", "  </sequence>", "</xmeml>", ""]
    return "\n".join(xml)


def build_fcpxml(kept, meta):
    meta = meta or {}
    info = editor.fps_info(meta.get("fps") or "30")
    clips = exportable_kept(kept)
    filename = meta.get("filename") or "media.mp4"
    media_path = meta.get("sourcePath") or filename
    src = encode_path_url(media_path).replace("file://localhost", "file://")
    is_video = bool(meta.get("hasVideo", True))
    duration = float(meta.get("duration") or 0)
    file_frames = max(1, round(duration * info["fps"])) if duration > 0 else 0
    seq_frames = sequence_duration_frames(clips)
    width = int(meta.get("width") or 1920) if is_video else 0
    height = int(meta.get("height") or 1080) if is_video else 0
    format_name = "FFVideoFormat" + ("1080p" if is_video else "Rate") + str(info["key"]).replace(".", "")
    xml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE fcpxml>",
        '<fcpxml version="1.9">',
        "  <resources>",
        f'    <format id="r1" name="{escape_xml(format_name)}" frameDuration="{info["frameDuration"]}" '
        f'width="{width}" height="{height}"/>',
        f'    <asset id="r2" name="{escape_xml(filename)}" src="{escape_xml(src)}" start="0s" '
        f'duration="{rational_time(file_frames, info)}" hasVideo="{1 if is_video else 0}" hasAudio="1" format="r1"/>',
        "  </resources>",
        "  <library>",
        '    <event name="ScriptCut">',
        f'      <project name="{escape_xml(meta.get("name") or filename + " cuts")}">',
        f'        <sequence format="r1" duration="{rational_time(seq_frames, info)}" tcStart="0s" '
        f'tcFormat="{"DF" if info["dropFrame"] else "NDF"}">',
        "          <spine>",
    ]
    offset = 0
    for i, clip in enumerate(clips):
        dur = clip["endFrame"] - clip["startFrame"]
        xml.append(
            f'            <asset-clip ref="r2" name="{escape_xml(filename + " [" + str(i + 1) + "]")}" '
            f'offset="{rational_time(offset, info)}" start="{rational_time(clip["startFrame"], info)}" '
            f'duration="{rational_time(dur, info)}" tcFormat="{"DF" if info["dropFrame"] else "NDF"}"/>'
        )
        offset += dur
    xml += ["          </spine>", "        </sequence>", "      </project>", "    </event>", "  </library>", "</fcpxml>", ""]
    return "\n".join(xml)


def build_json_cutlist(kept, duration):
    rows = []
    t = 0.0
    duration = max(0.0, float(duration or 0))
    for seg in exportable_kept(kept):
        if seg["start"] > t + 1e-9:
            rows.append({"start": t, "end": seg["start"], "keep": False})
        rows.append({"start": seg["start"], "end": seg["end"], "keep": True})
        t = max(t, seg["end"])
    if duration > t + 1e-9:
        rows.append({"start": t, "end": duration, "keep": False})
    if not rows and duration > 0:
        rows.append({"start": 0, "end": duration, "keep": False})
    return json.dumps(rows, indent=2) + "\n"


def _ts(seconds, comma=True):
    if seconds != seconds or seconds < 0:
        seconds = 0.0
    ms = int(round(seconds * 1000))
    hh, rem = divmod(ms, 3600000)
    mm, rem = divmod(rem, 60000)
    ss, milli = divmod(rem, 1000)
    sep = "," if comma else "."
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{milli:03d}"


def build_srt(captions):
    lines = []
    n = 1
    for cue in captions or []:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start, end = float(cue.get("start") or 0), float(cue.get("end") or 0)
        if end <= start:
            end = start + 0.04
        lines += [str(n), f"{_ts(start)} --> {_ts(end)}", text, ""]
        n += 1
    return "\n".join(lines)


def build_vtt(captions):
    body = ["WEBVTT", ""]
    for cue in captions or []:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        start, end = float(cue.get("start") or 0), float(cue.get("end") or 0)
        if end <= start:
            end = start + 0.04
        body += [f"{_ts(start, comma=False)} --> {_ts(end, comma=False)}", text, ""]
    return "\n".join(body)


def build_filter_graph(kept, has_video, has_audio):
    clips = exportable_kept(kept)
    if not has_audio:
        raise Problem("This file has no audio stream, so ScriptCut can't export a cut.")
    if not clips:
        raise Problem("Nothing is kept, so there is no clip to export. Keep at least one word or pause.")
    parts = []
    concat_ins = []
    for i, clip in enumerate(clips):
        start = f"{float(clip['start']):.6f}"
        end = f"{float(clip['end']):.6f}"
        if has_video:
            parts.append(f"[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,format=yuv420p[v{i}]")
            parts.append(f"[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{i}]")
            concat_ins.append(f"[v{i}][a{i}]")
        else:
            parts.append(f"[0:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS[a{i}]")
            concat_ins.append(f"[a{i}]")
    if has_video:
        parts.append("".join(concat_ins) + f"concat=n={len(clips)}:v=1:a=1[v][a]")
    else:
        parts.append("".join(concat_ins) + f"concat=n={len(clips)}:v=0:a=1[a]")
    return ";\n".join(parts) + "\n"


def _parse_progress_time(line):
    if line.startswith("out_time="):
        stamp = line.split("=", 1)[1].strip()
        match = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", stamp)
        if match:
            return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
    return None


def export_media(source, dest, kept, meta, progress=None, cancelled=None):
    meta = meta or {}
    if not meta.get("hasAudio"):
        raise Problem("This file has no audio stream, so ScriptCut can't export a cut.")
    exe = find_ffmpeg()
    if not exe:
        raise Problem("FFmpeg is missing, so ScriptCut can't export.")
    major, _ = probe_ffmpeg_version(exe)
    graph = build_filter_graph(kept, bool(meta.get("hasVideo")), True)
    folder = os.path.dirname(os.path.abspath(dest)) or "."
    os.makedirs(folder, exist_ok=True)
    fd, script = tempfile.mkstemp(prefix="scriptcut-filter-", suffix=".txt", dir=folder)
    os.close(fd)
    write_filter_script(script, graph)
    has_video = bool(meta.get("hasVideo"))
    cmd = [exe, "-y", "-hide_banner", "-i", source, *filter_complex_args(major, script)]
    if has_video:
        cmd += ["-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-fps_mode", "cfr",
                "-c:a", "aac", "-movflags", "+faststart"]
    else:
        cmd += ["-map", "[a]", "-c:a", "aac"]
        if dest.lower().endswith(".wav"):
            cmd = [exe, "-y", "-hide_banner", "-i", source, *filter_complex_args(major, script),
                   "-map", "[a]", "-c:a", "pcm_s16le"]
    cmd += ["-progress", "pipe:1", "-nostats", dest]
    total = 0.0
    fps = editor.exact_fps(meta.get("fps") or "30")
    for clip in exportable_kept(kept):
        total += (clip["endFrame"] - clip["startFrame"]) / fps if fps else max(0, clip["end"] - clip["start"])
    total = max(total, 0.001)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            creationflags=CREATE_NO_WINDOW,
        )
        assert proc.stdout is not None
        while True:
            if cancelled and cancelled():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise Problem("Export stopped.")
            line = proc.stdout.readline()
            if not line:
                break
            stamp = _parse_progress_time(line.strip())
            if stamp is not None and progress:
                progress(min(0.99, stamp / total), "Exporting")
            if line.strip() == "progress=end":
                break
        stderr = proc.stderr.read() if proc.stderr else ""
        code = proc.wait()
        if code != 0:
            raise Problem((stderr or "FFmpeg export failed.").strip().splitlines()[-1][:400])
        if progress:
            progress(1, "Exported")
        return dest
    except Exception:
        try:
            if dest and os.path.isfile(dest):
                os.remove(dest)
        except OSError:
            pass
        raise
    finally:
        try:
            os.remove(script)
        except OSError:
            pass


def unique_path(folder, stem, ext):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", stem).strip(" .")[:80] or "scriptcut"
    path = os.path.join(folder, stem + ext)
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem} {n}{ext}")
        n += 1
    return path
