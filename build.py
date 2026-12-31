"""Build a Windows onedir ScriptCut.exe and, optionally, the Inno Setup installer.

    .venv\\Scripts\\python build.py
    .venv\\Scripts\\python build.py --build-installer

Do not use --onefile. faster-whisper VAD assets need real files on disk.
Source runs (`python app.pyw`) are unchanged.
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist")
APP = os.path.join(DIST, "ScriptCut")
ICON = os.path.join(ROOT, "assets", "scriptcut.ico")
SPEC = os.path.join(ROOT, "scriptcut.spec")
ISS = os.path.join(ROOT, "installer", "scriptcut.iss")

COLLECT = ("faster_whisper", "ctranslate2", "onnxruntime", "imageio_ffmpeg", "webview")
HIDDEN = ("clr_loader", "pythonnet", "webview")


def version():
    ns = {}
    with open(os.path.join(ROOT, "scriptcut", "__init__.py"), encoding="utf-8") as fh:
        exec(fh.read(), ns)
    return ns["__version__"]


def ensure_icon():
    maker = os.path.join(ROOT, "assets", "make_icon.py")
    subprocess.run([sys.executable, maker], cwd=ROOT, check=True)
    if not os.path.isfile(ICON):
        raise SystemExit("assets/scriptcut.ico was not created.")


def pyinstaller_command():
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "ScriptCut",
        "--icon", ICON,
        "--add-data", os.path.join(ROOT, "web") + ";web",
        "--add-data", os.path.join(ROOT, "assets") + ";assets",
        "--distpath", DIST,
        "--workpath", os.path.join(ROOT, "build"),
        "--specpath", os.path.join(ROOT, "build"),
    ]
    for package in COLLECT:
        cmd += ["--collect-all", package]
    for name in HIDDEN:
        cmd += ["--hidden-import", name]
    cmd.append(os.path.join(ROOT, "app.pyw"))
    return cmd


def folder_size_mb(path):
    total = 0
    for where, _, files in os.walk(path):
        for name in files:
            total += os.path.getsize(os.path.join(where, name))
    return total / (1024 * 1024)


def first_existing(paths):
    for path in paths:
        if path and os.path.exists(path):
            return path
    return None


def find_under(root, names=(), suffixes=(), prefixes=()):
    hits = []
    if not os.path.isdir(root):
        return hits
    for where, _, files in os.walk(root):
        for name in files:
            lower = name.lower()
            if (
                name in names
                or any(lower.endswith(suf) for suf in suffixes)
                or any(lower.startswith(pre) for pre in prefixes)
            ):
                hits.append(os.path.join(where, name))
    return hits


def verify_build():
    exe = os.path.join(APP, "ScriptCut.exe")
    web = first_existing([
        os.path.join(APP, "_internal", "web", "index.html"),
        os.path.join(APP, "web", "index.html"),
    ])
    whisper_assets = []
    for base in (os.path.join(APP, "_internal"), APP):
        whisper_assets += find_under(os.path.join(base, "faster_whisper"), suffixes=(".onnx", ".npz", ".json"))
        whisper_assets += find_under(os.path.join(base, "faster_whisper", "assets"), suffixes=(".onnx",))
    ffmpeg = []
    for base in (os.path.join(APP, "_internal"), APP):
        ffmpeg = [
            p for p in find_under(base, prefixes=("ffmpeg",))
            if p.lower().endswith(".exe")
        ]
        if ffmpeg:
            break
    missing = []
    if not os.path.isfile(exe):
        missing.append(exe)
    if not web:
        missing.append("web/index.html")
    if not whisper_assets:
        missing.append("faster_whisper assets")
    if not ffmpeg:
        missing.append("bundled ffmpeg")
    if missing:
        raise SystemExit("Build check failed, missing: " + ", ".join(missing))
    print(f"EXE: {exe}")
    print(f"WEB: {web}")
    print(f"VAD: {whisper_assets[0]}")
    print(f"FFMPEG: {ffmpeg[0]}")
    print(f"Folder size: {folder_size_mb(APP):.1f} MB")


def find_iscc():
    found = shutil.which("ISCC.exe") or shutil.which("ISCC")
    if found:
        return found
    local_programs = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")
    patterns = [
        r"C:\Program Files (x86)\Inno Setup*\ISCC.exe",
        r"C:\Program Files\Inno Setup*\ISCC.exe",
        os.path.join(local_programs, "Inno Setup*", "ISCC.exe"),
    ]
    hits = []
    for pattern in patterns:
        hits.extend(glob.glob(pattern))
    hits.sort(reverse=True)
    return hits[0] if hits else None


def build_installer():
    iscc = find_iscc()
    if not iscc:
        print("Inno Setup is not installed. Install it, then rerun with --build-installer:")
        print("  winget install --id JRSoftware.InnoSetup -e")
        return False
    cmd = [iscc, f"/DAppVersion={version()}", ISS]
    print(" ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)
    setup = os.path.join(DIST, f"ScriptCut-Setup-{version()}.exe")
    if not os.path.isfile(setup):
        raise SystemExit(f"Installer was not created: {setup}")
    print(f"Installer: {setup} ({os.path.getsize(setup) / (1024 * 1024):.1f} MB)")
    return True


def main():
    parser = argparse.ArgumentParser(description="Build ScriptCut for Windows.")
    parser.add_argument("--build-installer", action="store_true", help="Compile installer/scriptcut.iss after the onedir build.")
    args = parser.parse_args()
    ensure_icon()
    subprocess.run(pyinstaller_command(), cwd=ROOT, check=True)
    # Keep the checked-in spec aligned with the same onedir layout.
    if not os.path.isfile(SPEC):
        raise SystemExit("scriptcut.spec is missing.")
    verify_build()
    if args.build_installer:
        build_installer()


if __name__ == "__main__":
    main()
