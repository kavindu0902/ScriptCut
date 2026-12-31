# ScriptCut

Free, local-first desktop 'Edit Video by Text' & bad-take remover for Windows. Zero cloud uploads, zero watermarks.

## Features

- Offline `faster-whisper` transcription with word-level timestamps
- Inline pause and silence cutting
- Filler-word removal
- Non-destructive retake detection
- Live skip-cut preview
- Exports: trimmed MP4, re-timed SRT/VTT, Premiere/Resolve XMEML, and Final Cut FCPXML

## Screenshot

Drop a studio screenshot at `assets/screenshot.png` to show the transcript, preview, and export panel here.

## Run from source

You need Windows 10 or 11 and **Python 3.11, 3.12, or 3.13**. Python 3.14 is not supported yet: faster-whisper 1.2.1 and its native packages target 3.13 and older.

1. Clone or download this repository.
2. Open `setup.bat` and wait for it to finish.
3. Open the `ScriptCut` shortcut it creates, or run:

```
.venv\Scripts\python app.pyw
```

FFmpeg is required. `setup.bat` installs `imageio-ffmpeg`, which provides an `ffmpeg` binary. A system FFmpeg on PATH is used when present. ScriptCut does **not** require `ffprobe`.

Projects are saved in `%USERPROFILE%\ScriptCut`.

### Use

1. Press **Open file**, or drop a clip onto the window. Multi-GB files stay where they are; ScriptCut reads them by path.
2. Press **Transcribe**. Default model is `tiny` (`int8`, CPU). `base` and `small` are optional.
3. Click a word to seek. Double-click or right-click a word or pause to keep/cut it.
4. Press **Export**. Choose trimmed MP4/audio, SRT/VTT, Premiere/Resolve XML, FCPXML, or a JSON cut-list.

Keyboard: `Space` play/pause, `Ctrl+Z` undo, `Ctrl+Y` redo, `←` / `→` seek.

## Build Windows `.exe` / Installer

From the project folder, with the venv active:

```
.venv\Scripts\python -m pip install pyinstaller
.venv\Scripts\python build.py
.venv\Scripts\python build.py --build-installer
```

`build.py` writes a folder app to `dist\ScriptCut\ScriptCut.exe` (PyInstaller `--onedir`, not `--onefile`). `--build-installer` compiles `installer\scriptcut.iss` when Inno Setup is installed and writes `dist\ScriptCut-Setup-1.0.0.exe`. If Inno Setup is missing, the build prints:

```
winget install --id JRSoftware.InnoSetup -e
```

The installer is per-user and does not ask for admin. Uninstalling removes the program folder and leaves projects and models in `%USERPROFILE%\ScriptCut`.

These EXEs are unsigned. Windows SmartScreen may say **Windows protected your PC**. Choose **More info**, then **Run anyway**, until the build is code-signed.

## Privacy

Everything runs locally. Transcription, editing, preview, and export stay on this computer. Files are not uploaded. Whisper models download once to `%USERPROFILE%\ScriptCut\models`.

The local server only listens on `127.0.0.1` and needs a key that changes each time the app opens.

## For developers

| File | What it holds |
|---|---|
| `app.pyw` | Starts the app |
| `scriptcut/window.py` | WebView2 window, or Edge/Chrome if that is missing |
| `scriptcut/server.py` | Local `127.0.0.1` API, session token, Range streaming |
| `scriptcut/transcribe.py` | faster-whisper, VAD, CUDA fallback |
| `scriptcut/editor.py` | Words, gaps, fillers, retakes, kept segments |
| `scriptcut/exporters.py` | FFmpeg probe/export, captions, XML, FCPXML, JSON |
| `scriptcut/project.py` | Projects, settings, undo/redo |
| `web/` | Plain HTML, CSS, and JavaScript |

Run the tests with `.venv\Scripts\python tests\test_core.py`. They do not load Whisper weights.

## License

MIT. See [LICENSE](LICENSE).

You are responsible for the rights to the media you edit.
