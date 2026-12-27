"""Owner-managed extra `inspect_local` roots (R39 F1.3).

`amazonia inspect add-root|remove-root|list` is terminal-only: no tool, action or schema
can change these roots. They are kept in the Home store (`inspect_roots/extra`). Until
the owner configures any, the user's Downloads folder is the only extra root: on Windows
from the Known Folder API (FOLDERID_Downloads), elsewhere from XDG_DOWNLOAD_DIR in
`~/.config/user-dirs.dirs`, and `~/Downloads` when neither answers.

A root is refused when it is the home directory, an ancestor of it or a drive; when it
is, contains or lies in the AMAZONIA state directory; when a path component below home
(or any component, outside home) is a credential name of `local_inspection.denied_parts`;
or when it does not exist. Links and junctions are resolved first. The same checks run
again on every stored or default root before `locate` uses it, so an invalid root is
dropped rather than trusted. Inside a root, every `locate` check still applies.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from .inspect_policy import _inside, _too_wide, denied_parts
from .tool_errors import ToolError

CATEGORY, KEY = "inspect_roots", "extra"
_FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def _windows_downloads():
    """Downloads from SHGetKnownFolderPath, or None when the API fails."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        guid = GUID.from_buffer_copy(UUID(_FOLDERID_DOWNLOADS).bytes_le)
        out = ctypes.c_wchar_p()
        lookup, free = ctypes.windll.shell32.SHGetKnownFolderPath, ctypes.windll.ole32.CoTaskMemFree
        lookup.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                           ctypes.POINTER(ctypes.c_wchar_p)]
        lookup.restype = ctypes.c_long  # HRESULT
        free.argtypes, free.restype = [ctypes.c_void_p], None
        result = lookup(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if result != 0 or not out.value:
                return None
            return Path(out.value)
        finally:
            free(ctypes.cast(out, ctypes.c_void_p))
    except Exception:  # noqa: BLE001 - any failure falls back to ~/Downloads; locate never crashes
        return None


def _xdg_downloads():
    """XDG_DOWNLOAD_DIR from ~/.config/user-dirs.dirs, or None."""
    home = Path.home()
    try:
        text = (home / ".config" / "user-dirs.dirs").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        match = re.match(r'\s*XDG_DOWNLOAD_DIR\s*=\s*"(.*)"\s*$', line)
        if match:
            value = match.group(1).replace("$HOME", str(home))
            path = Path(value)
            return path if path.is_absolute() and path != home else None
    return None


def _resolve_downloads() -> Path:
    try:
        found = _windows_downloads() if sys.platform == "win32" else _xdg_downloads()
    except Exception:  # noqa: BLE001 - fall back rather than fail a lookup
        found = None
    return found or Path.home() / "Downloads"


_known_downloads = _resolve_downloads


def _refused(message):
    return ToolError("PERMISSION_DENIED", message, retryable=False)


def check_root(store, raw) -> Path:
    """The resolved root, or ToolError naming the refusal."""
    try:
        real = Path(raw).expanduser().resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError):
        raise _refused("The path does not exist or cannot be resolved") from None
    if not real.is_dir():
        raise _refused("A root must be a directory")
    if _too_wide(real):
        raise _refused("The home directory, an ancestor of it or a drive cannot be a root")
    state = Path(store.root).resolve()
    if _inside(state, real) or _inside(real, state):
        raise _refused("The AMAZONIA state directory and its ancestors cannot be roots")
    home = Path.home().resolve()
    parts = real.relative_to(home).parts if _inside(real, home) else real.parts
    if denied_parts(parts):
        raise _refused("A root cannot contain credential directories")
    return real


def _configured(store):
    """The stored root list, or None when the owner has not configured any yet."""
    rec = store.get(CATEGORY, KEY)
    return list(rec["paths"]) if isinstance(rec, dict) and isinstance(rec.get("paths"), list) else None


OUTSIDE_HOME = ("default Downloads is outside your home folder; add it with amazonia inspect "
                "add-root")


def _default_root(store):
    """The default Downloads root, only when it resolves strictly inside home; else None."""
    try:
        real = check_root(store, str(_known_downloads()))
    except Exception:  # noqa: BLE001 - an unusable default is simply absent
        return None
    home = Path.home().resolve()
    return real if _inside(real, home) and real != home else None


def default_note(store):
    """Why the default Downloads root is not in effect, for `inspect list`; or None."""
    if _configured(store) is not None or _default_root(store) is not None:
        return None
    try:
        Path(_known_downloads()).resolve(strict=True)
    except Exception:  # noqa: BLE001
        return None
    return OUTSIDE_HOME


def list_roots(store) -> list[dict]:
    """The effective extra roots; an invalid stored or default root is left out.

    The default is kept only strictly inside home: a redirected Downloads (XDG or Known
    Folder pointing elsewhere) needs the owner's explicit add-root.
    """
    stored = _configured(store)
    if stored is None:
        default = _default_root(store)
        return [{"path": str(default), "default": True}] if default else []
    rows, seen = [], set()
    for raw in stored:
        try:
            real = check_root(store, raw)
        except ToolError:
            continue
        if real not in seen:
            seen.add(real)
            rows.append({"path": str(real), "default": False})
    return rows


def extra_roots(store) -> list[Path]:
    return [Path(row["path"]) for row in list_roots(store)]
