"""The ScriptCut window: WebView2 if it can, an Edge or Chrome app window if it can't."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import webbrowser

from . import project, server
from .paths import icon_path

SIZE = (1440, 900)
RUNTIME = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_window = None


def has_webview():
    if sys.platform != "win32":
        return False
    import winreg
    for root, path in (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{RUNTIME}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{RUNTIME}"),
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{RUNTIME}"),
    ):
        try:
            with winreg.OpenKey(root, path) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def pick_media():
    """Native Open File dialog. Returns a path or empty string."""
    if _window is not None:
        try:
            import webview
            chosen = _window.create_file_dialog(
                webview.OPEN_DIALOG,
                allow_multiple=False,
                file_types=("Media (*.mp4;*.mov;*.webm;*.mkv;*.mp3;*.wav;*.m4a)", "All files (*.*)"),
            )
            if chosen:
                return chosen[0]
            return ""
        except Exception:
            traceback.print_exc()
    return _win32_open()


def pick_folder(title="Choose a folder"):
    return _win32_folder(title)


def _win32_open():
    if sys.platform != "win32":
        return ""
    from ctypes import wintypes

    class OPENFILENAME(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", wintypes.LPVOID),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    buf = ctypes.create_unicode_buffer(32768)
    ofn = OPENFILENAME()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAME)
    ofn.lpstrFilter = "Media\0*.mp4;*.mov;*.webm;*.mkv;*.mp3;*.wav;*.m4a\0All\0*.*\0\0"
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = 32768
    ofn.lpstrTitle = "Open a video or audio file"
    ofn.Flags = 0x00080000 | 0x00001000 | 0x00000800  # EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST
    if ctypes.windll.comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        return buf.value
    return ""


def _win32_folder(title):
    if sys.platform != "win32":
        return ""
    try:
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(32768)
        # Fallback: ask via the same Open dialog isn't a folder picker; use SHBrowseForFolder lightly.
        browse = ctypes.windll.shell32.SHBrowseForFolderW
        class BROWSEINFO(ctypes.Structure):
            _fields_ = [
                ("hwndOwner", wintypes.HWND),
                ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", wintypes.LPWSTR),
                ("lpszTitle", wintypes.LPCWSTR),
                ("ulFlags", wintypes.UINT),
                ("lpfn", ctypes.c_void_p),
                ("lParam", wintypes.LPARAM),
                ("iImage", ctypes.c_int),
            ]
        display = ctypes.create_unicode_buffer(260)
        info = BROWSEINFO()
        info.pszDisplayName = ctypes.cast(display, wintypes.LPWSTR)
        info.lpszTitle = title
        info.ulFlags = 0x00000001 | 0x00000040  # BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
        pidl = ctypes.windll.shell32.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return ""
        ctypes.windll.shell32.SHGetPathFromIDListW(pidl, buf)
        ctypes.windll.ole32.CoTaskMemFree(pidl)
        return buf.value
    except Exception:
        traceback.print_exc()
        return ""


def show(url):
    """Open the window. True: it was our own, and it has been closed again. False: a browser has it now."""
    if has_webview() and not os.environ.get("SCRIPTCUT_BROWSER"):
        try:
            if own_window(url):
                return True
        except Exception:
            traceback.print_exc()
        server.show_window = None
    browser_window(url)
    return False


_drop_bound = False


def _bind_drop(window):
    """Attach native drop handlers after the WebView document exists."""
    global _drop_bound
    if _drop_bound:
        return True
    try:
        from webview.dom import DOMEventHandler
    except Exception:
        return False

    def on_drop(event):
        files = ((event or {}).get("dataTransfer") or {}).get("files") or []
        path = ""
        for item in files:
            path = (item or {}).get("pywebviewFullPath") or ""
            if path:
                break
        if not path:
            return
        server.note_drop(path)
        try:
            window.evaluate_js(
                "window.dispatchEvent(new CustomEvent('scriptcut-drop',{detail:{path:%s}}))"
                % json.dumps(path)
            )
        except Exception:
            traceback.print_exc()

    def on_drag(event):
        pass

    try:
        window.dom.document.events.dragover += DOMEventHandler(on_drag, True, True, debounce=400)
        window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        _drop_bound = True
        return True
    except Exception as e:
        # pywebview raises this if bind runs before the window has started.
        if "failed to start" in str(e).lower():
            return False
        traceback.print_exc()
        return False


def own_window(url):
    global _window
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ScriptCut")
    import webview
    window = webview.create_window(
        "ScriptCut", url, width=SIZE[0], height=SIZE[1], min_size=(960, 640),
        text_select=True, zoomable=True, background_color="#09090b",
    )
    _window = window
    server.pick_media = pick_media
    server.pick_folder = pick_folder
    state = {"failed": False, "leaving": False}

    def leave():
        blank = threading.Thread(target=lambda: window.run_js("location.replace('about:blank')"), daemon=True)
        blank.start()
        blank.join(2)
        time.sleep(0.4)
        window.destroy()

    def prepare():
        import System.Windows.Forms as WinForms
        from System.Drawing import Point, Size
        form = window.native
        handle = form.Handle.ToInt64()
        ico = icon_path()
        if ico:
            try:
                from System.Drawing import Icon
                form.Icon = Icon(ico)
            except Exception:
                traceback.print_exc()
        room = WinForms.Screen.FromControl(form).WorkingArea
        if form.Width > room.Width or form.Height > room.Height:
            form.Size = Size(min(form.Width, room.Width * 9 // 10), min(form.Height, room.Height * 9 // 10))
            form.Location = Point(room.X + (room.Width - form.Width) // 2, room.Y + (room.Height - form.Height) // 2)
            form.WindowState = WinForms.FormWindowState.Maximized

        def closing(_, args):
            if str(args.CloseReason) != "WindowsShutDown" and not state["leaving"]:
                state["leaving"] = args.Cancel = True
                form.Hide()
                threading.Thread(target=leave, daemon=True).start()

        def ready(view, args):
            if not args.IsSuccess:
                state["failed"] = state["leaving"] = True
                form.Close()
                return
            view.CoreWebView2.Settings.AreDefaultContextMenusEnabled = True

        def to_front():
            user = ctypes.windll.user32
            hwnd = ctypes.c_void_p(handle)
            if user.IsIconic(hwnd):
                user.ShowWindow(hwnd, 9)
            user.SetForegroundWindow(hwnd)

        form.FormClosing += closing
        form.webview.CoreWebView2InitializationCompleted += ready
        server.show_window = to_front

    def loaded():
        for _ in range(20):
            if _bind_drop(window):
                return
            time.sleep(0.15)

    def check():
        if not window.events.loaded.wait(60) and not state["leaving"]:
            state["failed"] = state["leaving"] = True
            window.destroy()

    window.events.before_show += prepare
    window.events.loaded += loaded
    start_kw = dict(
        gui="edgechromium", private_mode=False,
        storage_path=os.path.join(project.HOME, ".webview"),
    )
    ico = icon_path()
    if ico:
        start_kw["icon"] = ico
    webview.start(check, **start_kw)
    server.show_window = None
    _window = None
    return not state["failed"]


def browser_window(url):
    spots = [
        os.path.join(os.environ.get(v, ""), p)
        for p in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe")
        for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
    ]
    server.pick_media = pick_media
    server.pick_folder = pick_folder
    for exe in spots:
        if os.path.isfile(exe):
            subprocess.Popen([
                exe, f"--app={url}",
                f"--user-data-dir={os.path.join(project.HOME, '.window')}",
                f"--window-size={SIZE[0]},{SIZE[1]}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
            ])
            return
    webbrowser.open(url)
