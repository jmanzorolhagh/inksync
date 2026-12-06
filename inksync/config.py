from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "InkSync"
CONFIG = HOME / "config.json"

DEFAULTS = {
    "provider": "android",
    "hotkeys": {"capture": "F8", "raw": "F9", "preview": "F10",
                "changed": "Shift+F8", "clipboard": "Ctrl+Shift+F8"},
    "android": {"adb": "adb", "serial": "", "timeout": 12, "rotation": 0},
    "webcam": {"index": None, "backend": "auto", "width": 1920, "height": 1080,
               "controls": {"autofocus": 0}},
    "scrcpy": {"server": "", "camera_id": "", "encoder": "", "width": 0, "height": 0,
               "bitrate": 24000000, "fps": 15, "rotation": 0},
    "image": {"max_side": 3200, "grayscale": True, "trim": False,
              "auto_page": False, "min_sharpness": 8, "quality_check": True},
    "calibrations": {},
    "paste": {"auto_submit": False, "submit_delay": 4.0},
    "history": {"enabled": False, "limit": 30},
}


def merge(defaults, saved):
    result = deepcopy(defaults)
    for key, value in saved.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def load(path=CONFIG):
    if not path.exists():
        return deepcopy(DEFAULTS)
    return merge(DEFAULTS, json.loads(path.read_text(encoding="utf-8-sig")))


def save(settings, path=CONFIG):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     delete=False) as file:
        temp = Path(file.name)
        json.dump(settings, file, indent=2)
        file.write("\n")
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
