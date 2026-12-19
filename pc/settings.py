"""Persist the output mode and the chosen output device across restarts.

The file lives in the same per-user directory the adb helper already uses
(%LOCALAPPDATA%\\DontBuyMic), so it survives a PyInstaller one-file rebuild and
never sits inside the temporary unpack directory.

Only two things are stored:

  mode         "pc_mic" or "speaker"
  device_name  the device name the user picked, matched by name on the next run

A device index is deliberately not stored.  PortAudio numbers devices in the
order the drivers enumerate them, which changes when a cable is installed, a
headset is unplugged or Windows re-enumerates the devices.  Matching by name is
what makes the remembered choice meaningful.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

MODE_PC_MIC = "pc_mic"
MODE_SPEAKER = "speaker"
MODES = (MODE_PC_MIC, MODE_SPEAKER)

DEFAULT_MODE = MODE_PC_MIC

APP_DIR_NAME = "DontBuyMic"
SETTINGS_FILE_NAME = "settings.json"


def settings_dir():
    """Per-user directory for the app's own state, outside OneDrive."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_path():
    return settings_dir() / SETTINGS_FILE_NAME


def _geometry(value):
    """Return a safe (width, height, x, y) tuple, including negative origins."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        width, height, x, y = (int(item) for item in value)
    except (TypeError, ValueError, OverflowError):
        return None
    if width <= 0 or height <= 0:
        return None
    return (width, height, x, y)


def load():
    """Return saved settings, using defaults for missing or invalid values."""
    defaults = {"mode": DEFAULT_MODE, "device_name": None,
                "main_geometry": None, "advanced_geometry": None}
    try:
        raw = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaults
    if not isinstance(raw, dict):
        return defaults
    mode = raw.get("mode") if raw.get("mode") in MODES else DEFAULT_MODE
    name = raw.get("device_name")
    if not isinstance(name, str) or not name.strip():
        name = None
    else:
        name = name.strip()
    return {"mode": mode, "device_name": name,
            "main_geometry": _geometry(raw.get("main_geometry")),
            "advanced_geometry": _geometry(raw.get("advanced_geometry"))}


def save(mode, device_name, main_geometry=None, advanced_geometry=None, *, routes=None):
    """Write settings atomically, ignoring malformed geometry supplied by callers."""
    if mode not in MODES:
        mode = DEFAULT_MODE
    name = device_name.strip() if isinstance(device_name, str) and device_name.strip() else None
    payload = {"mode": mode, "device_name": name,
               "main_geometry": _geometry(main_geometry),
               "advanced_geometry": _geometry(advanced_geometry)}
    if routes is not None:
        payload["routes"] = dict(routes)
    target = settings_path()
    temporary = target.with_name(target.name + ".new")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    return payload

def load_routes():
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
        routes = data.get("routes", {})
        return {m: routes[m] for m in MODES if isinstance(routes.get(m), str) and routes[m]}
    except (ValueError, OSError, AttributeError, TypeError):
        return {}
