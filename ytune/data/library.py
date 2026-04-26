import json
import os
from datetime import datetime
from typing import Optional

from ytune import ROOT_DIR

_LIBRARY_FILE = os.path.join(ROOT_DIR, "library.json")


def load() -> list:
    if os.path.isfile(_LIBRARY_FILE):
        try:
            with open(_LIBRARY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return []


def add(title: str, url: str, channel: str, duration: int,
        file_path: str, audio_format: str) -> None:
    entries = load()
    if any(e["url"] == url for e in entries):
        return
    entries.append({
        "title": title,
        "channel": channel,
        "url": url,
        "duration": duration,
        "format": audio_format,
        "path": file_path,
        "added_at": datetime.now().isoformat(),
    })
    with open(_LIBRARY_FILE, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False)


def contains(url: str) -> bool:
    return any(e["url"] == url for e in load())


def get_path(url: str) -> Optional[str]:
    """Return local file path for url if it exists on disk, otherwise None."""
    for entry in load():
        if entry["url"] == url:
            path = entry.get("path", "")
            if os.path.isfile(path):
                return path
    return None
