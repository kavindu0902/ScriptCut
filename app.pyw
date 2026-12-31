"""Opens the ScriptCut window."""
import json
import os
import sys
import urllib.request


def complain(message):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "ScriptCut", 0x10)
    if sys.stdout:
        print(message)


def main():
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from scriptcut.project import HOME
    try:
        os.makedirs(HOME, exist_ok=True)
        if sys.stdout is None or sys.stderr is None:
            sys.stdout = sys.stderr = open(os.path.join(HOME, "log.txt"), "a", encoding="utf-8", buffering=1)
    except OSError as e:
        complain(f"ScriptCut can't save to {HOME}.\n\n{e}\n\nWindows or your antivirus may be blocking it.")
        sys.exit(1)
    try:
        from scriptcut.exporters import find_ffmpeg, probe_ffmpeg_version
        if not find_ffmpeg():
            raise RuntimeError("missing")
        probe_ffmpeg_version()
    except Exception:
        complain(
            "FFmpeg is missing, so ScriptCut can't open media or export cuts.\n\n"
            "Install FFmpeg, then open ScriptCut again.\n"
            "Windows: winget install FFmpeg\n"
            "Or download a build from https://ffmpeg.org and add ffmpeg.exe to PATH.\n\n"
            "If you ran setup.bat, imageio-ffmpeg should already provide a copy."
        )
        sys.exit(1)
    note = os.path.join(HOME, ".running")
    if already_open(note):
        return
    from scriptcut import server, window
    _, url = server.start()
    with open(note, "w", encoding="utf-8") as fh:
        json.dump({"url": url}, fh)
    try:
        if "--no-window" in sys.argv:
            print(url, flush=True)
        elif window.show(url):
            server.say_goodbye()
        server.wait_until_closed()
    finally:
        try:
            os.remove(note)
        except OSError:
            pass


def already_open(note):
    """Bring back the ScriptCut that is running, if there is one. Stale notes are cleared."""
    def ask(what, body=None):
        with urllib.request.urlopen(f"{base}/api/{what}?key={key}", body, timeout=3) as answer:
            return json.load(answer)

    try:
        with open(note, encoding="utf-8") as fh:
            url = json.load(fh)["url"]
        base, key = url.split("/?key=")
        ask("ping")
    except (OSError, ValueError, KeyError):
        try:
            os.remove(note)
        except OSError:
            pass
        return False
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    try:
        if ask("show", b"{}")["shown"]:
            return True
    except (OSError, ValueError, KeyError):
        pass
    from scriptcut import window
    if window.show(url):
        try:
            ask("bye", b"{}")
        except (OSError, ValueError):
            pass
    return True


if __name__ == "__main__":
    try:
        main()
    except ImportError as e:
        complain(f"A part of ScriptCut is missing ({e.name}). Run setup.bat, then open it again.")
        sys.exit(1)
    except Exception as e:
        import traceback
        if sys.stderr:
            traceback.print_exc()
        complain(f"ScriptCut couldn't start: {e}")
        sys.exit(1)
