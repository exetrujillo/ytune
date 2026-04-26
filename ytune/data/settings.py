import json
import os

from ytune import ROOT_DIR

_SETTINGS_FILE = os.path.join(ROOT_DIR, "settings.json")

DEFAULTS: dict = {
    "volume": 0.8,
    "save_local": True,
    "library_dir": os.path.expanduser("~/Music/ytune"),
    "audio_format": "mp3",
    "normalize": True,
    "max_search_results": 20,
}


def load() -> dict:
    if os.path.isfile(_SETTINGS_FILE):
        try:
            with open(_SETTINGS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {**DEFAULTS, **data}
        except (json.JSONDecodeError, OSError):
            pass
    return dict(DEFAULTS)


def save(settings: dict) -> None:
    with open(_SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)
