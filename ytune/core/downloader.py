import os
import shutil
import subprocess
from typing import Optional

import yt_dlp

from ytune import ROOT_DIR
from ytune.core.youtube import Track


def _ffmpeg_path() -> Optional[str]:
    local = os.path.join(ROOT_DIR, "ffmpeg", "bin", "ffmpeg.exe")
    if os.path.isfile(local):
        return local
    return shutil.which("ffmpeg")


def _normalize(file_path: str, ext: str) -> None:
    ffmpeg = _ffmpeg_path()
    if not ffmpeg:
        return
    temp = file_path[: -len(ext)] + "_norm" + ext
    try:
        subprocess.run(
            [ffmpeg, "-i", file_path, "-af", "loudnorm", "-y", temp],
            check=True,
            capture_output=True,
        )
        os.replace(temp, file_path)
    except subprocess.CalledProcessError:
        if os.path.exists(temp):
            os.unlink(temp)


def download(track: Track, settings: dict) -> Optional[str]:
    """Download track to library_dir. Returns file path or None on failure."""
    library_dir = os.path.expanduser(settings.get("library_dir", "~/Music/ytplayer"))
    os.makedirs(library_dir, exist_ok=True)

    fmt = settings.get("audio_format", "mp3")
    ext = f".{fmt}"
    title_ref: dict = {}

    def _hook(d: dict) -> None:
        if d["status"] == "finished":
            title_ref["filename"] = d["filename"]

    ydl_opts: dict = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(library_dir, "%(title)s.%(ext)s"),
        "noplaylist": True,
        "progress_hooks": [_hook],
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": fmt}],
        "quiet": True,
        "no_warnings": True,
    }

    cookies_path = os.path.join(ROOT_DIR, "cookies.txt")
    if os.path.isfile(cookies_path):
        ydl_opts["cookiefile"] = cookies_path

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([track.url])
    except Exception:
        return None

    raw = title_ref.get("filename")
    if not raw:
        return None

    file_path = raw.rsplit(".", 1)[0] + ext
    if not os.path.isfile(file_path):
        return None

    if settings.get("normalize", True):
        _normalize(file_path, ext)

    return file_path
