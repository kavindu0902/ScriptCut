"""Resolve web/, icons, and other assets from source or a frozen PyInstaller build."""
import os
import sys
from pathlib import Path


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def source_root():
    return Path(__file__).resolve().parent.parent


def executable_dir():
    return Path(sys.executable).resolve().parent


def resource_roots():
    """Candidate folders that may contain web/ and assets/."""
    roots = []
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        exe_dir = executable_dir()
        roots.append(exe_dir / "_internal")
        roots.append(exe_dir)
    roots.append(source_root())
    seen = set()
    out = []
    for root in roots:
        key = os.path.normcase(str(root))
        if key not in seen:
            seen.add(key)
            out.append(root)
    return out


def resource_root():
    for root in resource_roots():
        if (root / "web").is_dir() or (root / "assets").is_dir():
            return root
    return resource_roots()[0]


def find_resource(*parts):
    rel = Path(*parts)
    for root in resource_roots():
        path = root / rel
        if path.exists():
            return path
    return resource_root() / rel


def web_dir():
    path = find_resource("web")
    return str(path)


def icon_path():
    path = find_resource("assets", "scriptcut.ico")
    return str(path) if path.is_file() else ""
