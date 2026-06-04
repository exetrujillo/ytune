import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

from ytune import ROOT_DIR


class YouTubeSearchError(Exception):
    pass


def ytdlp_path() -> str:
    """Resolve the yt-dlp executable that matches the bundled yt_dlp package.

    A system-wide yt-dlp on PATH is often too old to extract YouTube streams
    (e.g. it fails with "Requested format is not available" once YouTube
    enforces SABR streaming). The yt-dlp installed alongside this interpreter
    (in the venv) is kept current via the project's dependencies, so prefer it
    for both searching and playback.
    """
    candidate = os.path.join(os.path.dirname(sys.executable), "yt-dlp")
    if os.path.isfile(candidate):
        return candidate
    return shutil.which("yt-dlp") or "yt-dlp"


@dataclass
class Track:
    title: str
    url: str
    duration: int
    channel: str

    def duration_str(self) -> str:
        if self.duration <= 0:
            return "--:--"
        h, rem = divmod(self.duration, 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m}:{s:02d}"


def _cookie_args() -> list[str]:
    path = os.path.join(ROOT_DIR, "cookies.txt")
    if os.path.isfile(path):
        with open(path, errors="ignore") as f:
            if f.readline().strip().startswith("# Netscape HTTP Cookie File"):
                return ["--cookies", path]
    return ["--cookies-from-browser", "firefox"]


def _parse_entry(raw: dict) -> Track:
    url = raw.get("url") or raw.get("webpage_url") or raw.get("id", "")
    if url and not url.startswith("http"):
        url = f"https://www.youtube.com/watch?v={url}"
    return Track(
        title=raw.get("title") or "Unknown",
        url=url,
        duration=int(raw.get("duration") or 0),
        channel=raw.get("channel") or raw.get("uploader") or "",
    )


def search(query: str, max_results: int = 20) -> list[Track]:
    cmd = [
        ytdlp_path(),
        f"ytsearch{max_results}:{query}",
        "--dump-json",
        "--flat-playlist",
        "--no-warnings",
        "--no-playlist",
    ] + _cookie_args()

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except FileNotFoundError:
        raise YouTubeSearchError("yt-dlp not found — install it: sudo apt install yt-dlp")
    except subprocess.TimeoutExpired:
        raise YouTubeSearchError("Search timed out — check your internet connection")

    tracks: list[Track] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            tracks.append(_parse_entry(json.loads(line)))
        except (json.JSONDecodeError, KeyError):
            continue

    if not tracks and result.returncode != 0:
        raise YouTubeSearchError(f"yt-dlp error: {result.stderr.strip()[:200]}")

    return tracks
