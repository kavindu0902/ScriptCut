"""faster-whisper runner: CPU int8 by default, CUDA with a remembered fallback."""
import os
import subprocess
import threading

from . import editor, exporters, project
from .project import Problem

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FILLER_PROMPT = (
    "Um, uh, hmm, mm, er, ah. Well, um, I was thinking, uh, you know, "
    "hmm, maybe we should start. Uh, okay."
)
VAD_PARAMETERS = {"min_silence_duration_ms": 500, "speech_pad_ms": 200}

_cuda_failed = False
_model_lock = threading.Lock()
_loaded = {"key": None, "model": None, "device": "cpu"}


def filler_prompt():
    # Whisper's prompt window is 224 tokens; this string is far smaller.
    return FILLER_PROMPT


def cuda_device_count():
    try:
        import ctranslate2
        return int(ctranslate2.get_cuda_device_count() or 0)
    except Exception:
        return 0


def _download_root():
    path = os.path.join(project.HOME, "models")
    os.makedirs(path, exist_ok=True)
    return path


def _import_whisper():
    try:
        from faster_whisper import WhisperModel
        return WhisperModel
    except ImportError:
        raise Problem("faster-whisper isn't installed. Run setup.bat, then open ScriptCut again.")


def load_model(name, cpu_threads):
    """Load tiny/base/small. Prefer CUDA when it actually works; otherwise CPU int8."""
    global _cuda_failed
    WhisperModel = _import_whisper()
    name = name if name in project.MODEL_CHOICES else "tiny"
    threads = max(1, int(cpu_threads or project.default_cpu_threads()))
    root = _download_root()
    key = (name, threads, "cuda" if (not _cuda_failed and cuda_device_count() > 0) else "cpu")
    with _model_lock:
        if _loaded["model"] is not None and _loaded["key"] == key:
            return _loaded["model"], _loaded["device"]
        model = None
        device = "cpu"
        if key[2] == "cuda":
            try:
                model = WhisperModel(
                    name, device="cuda", compute_type="float16",
                    cpu_threads=threads, download_root=root,
                )
                device = "cuda"
            except Exception:
                _cuda_failed = True
                model = None
        if model is None:
            model = WhisperModel(
                name, device="cpu", compute_type="int8",
                cpu_threads=threads, download_root=root,
            )
            device = "cpu"
        _loaded.update(key=(name, threads, device), model=model, device=device)
        return model, device


def _cpu_reload(name, cpu_threads):
    global _cuda_failed
    _cuda_failed = True
    with _model_lock:
        _loaded.update(key=None, model=None, device="cpu")
    return load_model(name, cpu_threads)


def decode_audio_16k(path, duration=0, progress=None, cancelled=None):
    """Decode speech audio with FFmpeg so transcription does not depend on PyAV's av.open API."""
    try:
        import numpy as np
    except ImportError:
        raise Problem("NumPy isn't installed. Run setup.bat, then open ScriptCut again.")
    exe = exporters.find_ffmpeg()
    if not exe:
        raise Problem("FFmpeg is missing, so ScriptCut can't read the audio.")
    proc = subprocess.Popen(
        [exe, "-hide_banner", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", "16000",
         "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW,
    )
    chunks = []
    got = 0
    expected = max(0.0, float(duration or 0)) * 16000 * 4
    try:
        assert proc.stdout is not None
        while True:
            if cancelled and cancelled():
                proc.kill()
                raise Problem("Transcription stopped.")
            buf = proc.stdout.read(65536)
            if not buf:
                break
            chunks.append(buf)
            got += len(buf)
            if progress and expected > 0:
                progress(0.08 + 0.10 * min(1.0, got / expected), "Reading audio")
        stderr = proc.stderr.read() if proc.stderr else b""
        code = proc.wait(timeout=600)
    except Problem:
        raise
    except Exception:
        proc.kill()
        raise
    raw = b"".join(chunks)
    if code != 0 and not raw:
        err = (stderr or b"").decode("utf-8", "replace").strip() or "FFmpeg couldn't decode the audio."
        raise Problem(err)
    audio = np.frombuffer(raw, dtype=np.float32)
    if audio.size == 0:
        raise Problem("This file has no audio stream, so there is nothing to transcribe.")
    return audio


def transcribe_file(path, *, model_name="tiny", cpu_threads=None, detect_fillers=True,
                    duration=0, progress=None, cancelled=None):
    if not os.path.isfile(path):
        raise Problem("That media file isn't there any more.")
    cpu_threads = cpu_threads or project.default_cpu_threads()
    if progress:
        progress(0.02, "Loading model")
    model, device = load_model(model_name, cpu_threads)
    if cancelled and cancelled():
        raise Problem("Transcription stopped.")
    if progress:
        progress(0.08, "Reading audio")
    audio = decode_audio_16k(path, duration=duration, progress=progress, cancelled=cancelled)
    if cancelled and cancelled():
        raise Problem("Transcription stopped.")
    if progress:
        progress(0.18, "Transcribing")
    kwargs = {
        "word_timestamps": True,
        "vad_filter": True,
        "vad_parameters": dict(VAD_PARAMETERS),
        "beam_size": 1,
    }
    if detect_fillers:
        kwargs["initial_prompt"] = filler_prompt()

    def run(active_model, active_device):
        segments, info = active_model.transcribe(audio, **kwargs)
        iterator = iter(segments)
        try:
            first = next(iterator)
        except StopIteration:
            first = None
        except Exception:
            if active_device == "cuda":
                raise _CudaFailed()
            raise
        words = []
        total = float(duration or getattr(info, "duration", 0) or 0)

        def take(segment):
            if cancelled and cancelled():
                raise Problem("Transcription stopped.")
            if progress and total > 0:
                part = min(1.0, float(getattr(segment, "end", 0) or 0) / total)
                progress(min(0.99, 0.18 + 0.81 * part), "Transcribing")
            for word in getattr(segment, "words", None) or []:
                text = str(getattr(word, "word", "") or "").strip()
                if not text:
                    continue
                words.append({
                    "text": text,
                    "start": float(getattr(word, "start", 0) or 0),
                    "end": float(getattr(word, "end", 0) or 0),
                    "prob": float(getattr(word, "probability", 0) or 0),
                })

        if first is not None:
            take(first)
        for segment in iterator:
            take(segment)
        if progress:
            progress(1, "Transcribed")
        return words

    try:
        return run(model, device)
    except _CudaFailed:
        model, device = _cpu_reload(model_name, cpu_threads)
        return run(model, device)
    except Problem:
        raise
    except Exception as e:
        if device == "cuda":
            model, device = _cpu_reload(model_name, cpu_threads)
            try:
                return run(model, device)
            except Problem:
                raise
            except Exception as inner:
                raise Problem(f"Transcription failed: {inner}")
        raise Problem(f"Transcription failed: {e}")


class _CudaFailed(Exception):
    pass


def words_to_tokens(words, duration, data):
    tokens = editor.interleave_gaps(words, duration, data.get("minSilenceSec") or 0.4)
    if data.get("detectFillers", True):
        tokens = editor.apply_fillers(tokens, data.get("fillers") or project.DEFAULT_FILLERS)
    tokens = editor.detect_retakes(
        tokens, data.get("retakeThreshold") or 0.82, data.get("retakeWindowSec") or 8.0
    )
    return tokens
