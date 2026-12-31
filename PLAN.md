# PLAN — ScriptCut

Local-first desktop “Edit Video by Text” and bad-take remover. Offline alternative to Descript / TimeBolt / Gling: no cloud, no accounts, no watermarks.

Reuse Shortsmith’s desktop shell (`app.pyw` + pywebview WebView2 / Edge / Chrome + `127.0.0.1` HTTP server + per-launch session token + plain HTML/CSS/JS in `web/`) and Silence Remover’s pad / merge / frame-round / XMEML / FCPXML / FFmpeg math.

## 1. File structure

```
scriptcut/
  app.pyw                 # entry, HOME log, single-instance guard, FFmpeg check
  scriptcut\
    __init__.py           # version
    window.py             # pywebview EdgeChromium; Edge/Chrome --app fallback; drop + picker
    server.py             # ThreadingHTTPServer, session token, Range / 206 / HEAD / 416
    transcribe.py         # faster-whisper, CUDA fallback, VAD params, progress / cancel
    editor.py             # words, gaps, fillers, retakes, pad / merge / frames
    exporters.py          # probe, MP4, SRT/VTT, XMEML, FCPXML, JSON cut-list
    project.py            # save/load, undo/redo, settings, HOME folder
  web\
    index.html            # classic markup, inline SVG favicon, zero build step
    styles.css            # obsidian studio layout
    app.js                # classic script, no React / Vite / Node
  tests\
    test_core.py          # unit tests; no Whisper weights
  setup.bat
  build.py                # PyInstaller note + packaging entry
  requirements.txt
  README.md
  PLAN.md
```

**`app.pyw`** — same launch path as Shortsmith: create `HOME`, redirect stdout/stderr to `HOME\log.txt` when opened without a console, refuse a second instance by pinging the running URL in `HOME\.running`. If ping fails, treat `.running` as stale (crash leftover), delete it, and start normally. Probe `ffmpeg -version` once at startup. If FFmpeg is missing, show a clear install message and stop.

**`scriptcut/window.py`** — Shortsmith’s WebView2 registry check, pywebview `gui="edgechromium"`, dark title bar, Edge/Chrome `--app=` fallback. AppUserModelID `ScriptCut`. Window ~1440×900, min ~960×640. Native Open File picker stays prominent. On the pywebview path, bind `window.dom.document.events.drop` and read `pywebviewFullPath` so multi-GB files are referenced in place and never copied over HTTP.

**`scriptcut/server.py`** — `ThreadingHTTPServer` on `127.0.0.1` port `0` (never single-threaded `HTTPServer`), so video streaming cannot block API polling or cancel. Per-launch `KEY = secrets.token_urlsafe(18)`. Reject wrong `Host` and missing/mismatched `X-Key` / `?key=`. Serve `web/` statically. One background job at a time (transcribe, export, model download) with progress, message, and cancel.

**Media streaming (`GET`/`HEAD /api/media`):** `Accept-Ranges: bytes`. Honour open-ended `bytes=START-`, bounded `bytes=START-END`, and suffix `bytes=-N`. Unsatisfiable ranges return `416` with `Content-Range: bytes */size`. Stream 256 KiB chunks from disk. `Content-Type` by extension: `.mp4` `video/mp4`, `.mov` `video/quicktime`, `.webm` `video/webm`, `.mkv` `video/x-matroska`, `.mp3` `audio/mpeg`, `.wav` `audio/wav`, `.m4a` `audio/mp4`.

Also: project CRUD, transcribe start/progress/cancel, waveform peaks, apply editor actions, export, open-in-Explorer, ping/show/bye, native pick, dropped-path handoff.

**`scriptcut/transcribe.py`** — `faster-whisper` defaults: `model="tiny"`, `compute_type="int8"`, `cpu_threads=max(1, cpu_count - 1)`, `vad_filter=True`, `word_timestamps=True`. Explicit `vad_parameters`: `min_silence_duration_ms=500`, `speech_pad_ms=200` (the library default of 2000 ms barely skips pauses). Models: `tiny` / `base` / `small`. Download weights into `HOME\models`. Background thread; segment-level progress; cancel between segments.

CUDA: probe safely (`ctranslate2.get_cuda_device_count()` plus a dry load). Wrap **both** `WhisperModel(..., device="cuda")` **and** the first `transcribe` segment in a fallback to `device="cpu"`, `compute_type="int8"`. Remember the fallback for the rest of the process if CUDA, cuDNN, or cuBLAS DLLs are missing.

When Detect fillers is on, pass an `initial_prompt` of natural disfluencies (`um`, `uh`, `hmm`, `mm`, `er`, `ah`) kept well under 224 tokens.

**`scriptcut/editor.py`** — word-level edit decision model. Build gap/silence blocks from RMS (FFmpeg-extracted mono PCM) and Whisper word gaps. Filler detector (single- and multi-word). Fuzzy retake detector. Padding, overlap merge, micro-gap merge, FPS frame rounding. Manual cuts update derived `keptSegments` and the waveform. Empty `keptSegments` is a valid state: stats and exporters must not crash or divide by zero. Pure functions so tests never load Whisper.

**`scriptcut/exporters.py`** — FFmpeg probe + trimmed MP4, re-timed SRT/VTT, Premiere/Resolve XMEML, Final Cut/Resolve FCPXML, JSON cut-list.

FFmpeg 7/8/9 compatibility:

- Probe `ffmpeg -version` once. Major ≥ 7: `-/filter_complex <file>`. FFmpeg 6.x or older: `-filter_complex_script <file>`. FFmpeg 9 removed `-filter_complex_script` and `-vsync`.
- Always `-fps_mode cfr`. Never `-vsync`.
- Write filter scripts as UTF-8 **without BOM**.
- `imageio-ffmpeg` does **not** bundle ffprobe. Parse duration, width, height, fps, rotation, and video/audio stream presence from `ffmpeg -i <path> -hide_banner` stderr. Use ffprobe only if it is present on PATH.
- Every trimmed chunk: `setpts=PTS-STARTPTS` / `asetpts=PTS-STARTPTS`. Video: `format=yuv420p`.
- `-progress pipe:1` for real percent progress and cancel.
- Audio-only: `concat=n=N:v=0:a=1`.
- No audio stream: clear error, no export.

**`scriptcut/project.py`** — `HOME = %USERPROFILE%\ScriptCut` (not Videos/Documents; Windows ransomware protection blocks new apps there). Each project is a folder with `project.json`. Atomic writes with retry on `PermissionError`. `check_folder()` write-test before saving exports. Undo/redo stacks of editor snapshots. Settings: model, `cpu_threads`, filler list, padding, FPS, save folder.

**`web/`** — drop zone + prominent native Open File picker, video stage, live waveform, clickable transcript, settings, Export. Keyboard: `Space` play/pause, `Ctrl+Z` / `Ctrl+Y` undo/redo, `←`/`→` seek. Inline SVG favicon. Classic scripts, zero build step.

**`tests/test_core.py`** — fillers (single + multi-word), retakes (including stopword / short-phrase non-false-positives), padding / overlap / micro-gap merge, frame-rounded subtitle re-timing, silent / no-speech clips, `ffmpeg -i` stderr metadata parsing, FFmpeg flag selection (v6 vs v7/9), XML escaping / `%26` `%23` `%3F` pathurl. Runnable with `python tests\test_core.py` and no model files.

**`setup.bat` / `build.py` / `requirements.txt` / `README.md`** — venv + pip like Shortsmith; shortcut via `pythonw.exe app.pyw`. Prefer Python 3.11–3.13. If only 3.14 is found, warn clearly: faster-whisper 1.2.1 and its native deps are the supported path on ≤3.13. Requirements: `faster-whisper`, `numpy`, `imageio-ffmpeg`, `pywebview` (Windows). `build.py` documents PyInstaller `--windowed`, collect `faster_whisper` / `ctranslate2` / `imageio_ffmpeg`, add `web/`. README: install, FFmpeg, models, privacy, Free vs Pro seam, export notes.

## 2. Core data model

All times are seconds (`float`) until export, then integer frames.

**Word token**

```json
{
  "id": "w12",
  "text": "um",
  "start": 4.12,
  "end": 4.38,
  "prob": 0.81,
  "status": "cut",
  "reason": "filler",
  "retakeGroupId": null
}
```

`status`: `"keep"` | `"cut"`.  
`reason`: `"manual"` | `"filler"` | `"silence"` | `"retake"` | `null`.

**Gap / silence block** (inline in the transcript, same toggle UX as words)

```json
{
  "id": "g4",
  "kind": "gap",
  "start": 4.38,
  "end": 5.10,
  "duration": 0.72,
  "status": "cut",
  "reason": "silence"
}
```

Gaps shorter than `minSilenceSec` stay as keep (breath). Gaps ≥ `minSilenceSec` default to cut, unless the user toggles them.

**Transcript row** = ordered mix of words and gaps. Click a row to seek. Click status to toggle keep/cut (`reason: "manual"`). Manual cuts must show on the waveform and in derived `keptSegments`.

**Derived `keptSegments`** (never written back onto the source file):

1. Collect keep-status words and gaps.
2. Pad each kept span by `preMs` / `postMs`.
3. Merge overlaps.
4. Merge remaining gaps shorter than `minGapToCutSec`.
5. Clamp to `[0, duration]`.
6. Round to frames with the project FPS (`30000/1001` for 29.97, `24000/1001` for 23.976).
7. Drop zero-frame clips.
8. If nothing remains, return `[]` and zero-safe stats (`cutPercent` is 0 when duration is 0, else 100).

```json
{ "start": 1.02, "end": 4.10, "startFrame": 31, "endFrame": 123 }
```

**Project config**

```json
{
  "sourcePath": "D:\\clips\\talk.mp4",
  "fps": "29.97",
  "padding": { "preMs": 80, "postMs": 120 },
  "minSilenceSec": 0.40,
  "minGapToCutSec": 0.12,
  "fillers": ["um", "uh", "hmm", "mm", "er", "ah", "like", "you know"],
  "retakeThreshold": 0.82,
  "retakeWindowSec": 8.0,
  "detectFillers": true,
  "model": "tiny",
  "cpuThreads": 4
}
```

`cpuThreads` default is `max(1, cpu_count - 1)`. FPS choices: `23.976 | 24 | 25 | 29.97 | 30 | 50 | 60`.

**Undo / redo** — each toggle, filler pass, retake apply, and padding change pushes a snapshot of tokens + config. `Ctrl+Z` / `Ctrl+Y`. Cap history (e.g. 100).

## 3. Critical technical guardrails and edge cases

**Whisper fillers.** Default Whisper often drops `um`, `uh`, `hmm`, `mm`. When Detect fillers is on, seed `initial_prompt` with a short conversational string that includes those tokens. Keep the prompt well under 224 tokens. Match fillers after normalizing punctuation and case (`Um,` → `um`). Multi-word fillers (`you know`) match consecutive words.

**Low-end CPU.** Default model `tiny`, `int8`, `vad_filter=True` with `min_silence_duration_ms=500` and `speech_pad_ms=200`. `cpu_threads` defaults to `max(1, cpu_count - 1)`. Cancel transcription mid-run; discard partial words. Probe CUDA at transcribe start. If `WhisperModel(..., device="cuda")` or the first transcribed segment fails (missing CUDA / cuDNN / cuBLAS DLLs), fall back to CPU `int8` and remember that fallback.

**Non-destructive retakes.** Normalize text (lowercase, strip punctuation). Skip already-cut words. Require a window of **≥ 4 non-trivial words**. Ignore stopword-only repeats (`the the the the`, `and then and then`). Slide windows; if a later window is similar to an earlier one above `retakeThreshold` and within `retakeWindowSec`, mark the **earlier** window `reason: "retake"` with a shared `retakeGroupId`. Merge overlapping matches into one group. UI: strikethrough + badge. Do not auto-cut. One-click **Keep Take** / **Cut Earlier Take**. Undo/redo covers the choice.

**Re-timed captions.** Iterate only words with `status == "keep"`. Locate the containing `keptSegment[i]`. Cumulative output offset uses **frame-rounded** segment durations: `(endFrame - startFrame) / exactFps`. Map the word into that segment, then clamp `[outStart, outEnd]` to the segment’s output bounds. Words in a cut span are omitted. Empty kept timeline → empty subtitle file, no crash.

**Exporter parity** (port from Silence Remover, do not invent new rules):

- 29.97: `<timebase>30</timebase><ntsc>TRUE</ntsc>`, drop-frame timecode, FCPXML `1001/30000s`.
- 23.976: `<timebase>24</timebase><ntsc>TRUE</ntsc>`, FCPXML `1001/24000s`.
- Integer FPS: matching timebase, `<ntsc>FALSE</ntsc>`, `1/N s`.
- `<pathurl>`: `file://localhost` + URI path; encode `&` as `%26`, `#` as `%23`, `?` as `%3F`.
- XML text: escape `& < > " '`.
- FFmpeg graph lives in a UTF-8 (no BOM) filter file. FFmpeg 7+: `-/filter_complex`. FFmpeg 6.x or older: `-filter_complex_script`. Always `-fps_mode cfr`.
- Probe width/height/fps/rotation/duration from `ffmpeg -i` stderr (ffprobe only if on PATH). Do not hardcode 1920×1080.
- Source file is read-only. Exports write new files.

**UI aesthetic.** Neutral obsidian/charcoal studio:

- Video stage `#09090b`
- Panels `#111113`
- Hairlines `1px solid rgba(255,255,255,0.08)`
- Solid white primary **Export** button
- Inline SVG favicon
- Layout: video preview + live waveform timeline + clickable transcript side by side
- Cut words: muted + strikethrough; retakes: badge; gaps: compact pause chips
- Manual cuts tint the waveform as cut regions

Waveform peaks come from FFmpeg-decoded mono PCM downsampled to canvas width. Playhead follows `<video>` time.

**Open-source / Pro seam.** v1 works fully free locally: no login, no DRM, no feature lock. Modular boundaries documented in README:

| Free (v1 core) | Optional future Pro pack |
|---|---|
| Single-file edit, transcript, fillers, retakes, silence | Batch folder queue |
| MP4 + SRT/VTT + JSON | XMEML / FCPXML pack |
| Built-in filler list | Custom filler dictionaries |

Keep exporter and batch entry points as separate functions so a Pro pack can wrap them later without rewriting the editor.

**Failure handling**

- FFmpeg missing: startup dialog with install steps (`winget install FFmpeg` or add to PATH). `imageio-ffmpeg` may supply an `ffmpeg` binary; still verify it runs. Do not require ffprobe.
- Silent / no-speech clip: empty word list, one full-duration gap. Stats and exporters must not divide by zero or emit `NaN`. Empty `keptSegments` is allowed.
- No audio stream: refuse transcription and MP4 export with a clear error.
- `HOME` or export folder blocked (Windows ransomware protection): same message pattern as Shortsmith; suggest another folder or allow the app in Windows Security.
- Drag-and-drop uses `pywebviewFullPath` when available. Native Open File picker is always available. Multi-GB files are referenced by path, not uploaded over HTTP.
- Stale `HOME\.running` after a crash: ping fails → delete the note → start a new instance.
- Missing source on reopen: show a relink prompt; do not crash.
- Transcription cancel, export cancel, disk full, corrupt media: surface a readable error; leave the original file untouched.

**`setup.bat` Python.** Prefer 3.11, then 3.12, then 3.13. If only 3.14 is present, print a clear warning that faster-whisper 1.2.1 wheels and native deps target ≤3.13, and stop.

## 4. Two-day build checklist

1. **Scaffold the shell.** Create the tree in §1, `setup.bat`, `requirements.txt`, `app.pyw` single-instance + stale `.running` recovery + FFmpeg version probe, `window.py` with drop `pywebviewFullPath` and native picker, `server.py` with `ThreadingHTTPServer`, session token, and full Range/HEAD/416 streaming, empty `web/` studio layout. Confirm the window opens and a dropped MP4 seeks.

2. **Project + editor core.** Implement `project.py` (HOME, save/load, undo/redo, settings) and `editor.py` (tokens, gaps, fillers, retakes with ≥4 non-trivial words, pad/merge/frame-round, empty keptSegments). Write `tests/test_core.py` for fillers, retakes, padding/merge, silent clip. Tests pass with no Whisper weights.

3. **Transcription.** `transcribe.py`: model download (`tiny`/`base`/`small`), safe CUDA probe, `WhisperModel` + first-segment CPU fallback, `int8` + explicit VAD params + word timestamps, filler `initial_prompt`, background progress, cancel. Wire API + UI progress. Persist words into the project.

4. **Interactive editor UI.** Transcript click-to-seek and keep/cut toggles, inline gap chips, retake badges + Keep/Cut Earlier Take, waveform that reflects manual cuts, skip-cut preview, padding/FPS/filler settings, `Ctrl+Z`/`Ctrl+Y`, drag-drop and native picker.

5. **Exporters.** Probe via `ffmpeg -i` stderr. MP4 via version-selected filter-script flag, `setpts`/`asetpts`, `yuv420p`, `-fps_mode cfr`, `-progress pipe:1`, audio-only path, no-audio error. Re-timed SRT/VTT using frame-rounded offsets. XMEML (29.97 / 23.976 NTSC rules, `%26` pathurl), FCPXML rational times, JSON cut-list. Extend tests for subtitle re-timing, stderr parsing, FFmpeg v6 vs v7/9 flags, and XML frame math.

6. **Harden and document.** No-speech, missing FFmpeg, blocked folders, cancel mid-job, missing source, stale `.running`. README: install, privacy, Free vs Pro seam, export notes. `build.py` PyInstaller note. End-to-end: open → transcribe → cut fillers/retakes/silence → export MP4 + SRT. Run `python tests\test_core.py`.

After step 6, v1 is a working local ScriptCut. Pro pack items stay unimplemented and documented.
