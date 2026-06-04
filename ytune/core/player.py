import atexit
import json
import os
import socket
import subprocess
import threading
import time
from typing import Callable, Optional

from ytune import ROOT_DIR
from ytune.core.youtube import Track, ytdlp_path


class PlayerError(Exception):
    pass


class Player:
    def __init__(self):
        self._proc: Optional[subprocess.Popen] = None
        self._sock_path = f"/tmp/ytplayer_{os.getpid()}.sock"
        self._sock: Optional[socket.socket] = None
        self._lock = threading.Lock()
        self._state = "stopped"
        self._current_track: Optional[Track] = None
        self._position: float = 0.0
        self._duration: float = 0.0
        self._volume: float = 1.0
        self._on_end: Optional[Callable[[], None]] = None
        self._req_id = 0
        self._stop_threads = threading.Event()
        self._last_vol_change = 0.0
        self._last_error: Optional[str] = None
        self._loading = False
        atexit.register(self.quit)

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        cookies = self._find_cookies()
        cmd = [
            "mpv",
            "--no-video",
            "--idle=yes",
            "--really-quiet",
            "--no-terminal",
            f"--input-ipc-server={self._sock_path}",
            "--ao=pulse,alsa,pipewire",
            "--tls-verify=no",
            "--audio-buffer=0.5",
            "--ytdl-format=bestaudio/best",
            f"--script-opts=ytdl_hook-ytdl_path={ytdlp_path()}",
        ]
        if cookies:
            cmd.append(f"--ytdl-raw-options=cookies={cookies}")
        else:
            cmd.append("--ytdl-raw-options=cookies-from-browser=firefox")

        try:
            self._proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
        except FileNotFoundError:
            raise PlayerError("mpv not found — install it: sudo apt install mpv")

        for _ in range(30):
            if os.path.exists(self._sock_path):
                break
            time.sleep(0.1)
        else:
            self._proc.terminate()
            raise PlayerError("mpv IPC socket never appeared")

        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.connect(self._sock_path)
        self._sock.settimeout(1.0)

        threading.Thread(target=self._event_reader, daemon=True).start()

        self._send_command("observe_property", 1, "time-pos")
        self._send_command("observe_property", 2, "duration")
        self._send_command("observe_property", 3, "pause")
        self._send_command("observe_property", 4, "volume")

        self.set_volume(self._volume)

    def play(self, track: Track, url_override: Optional[str] = None) -> None:
        with self._lock:
            self._current_track = track
            self._position = 0.0
            self._duration = float(track.duration)
            self._state = "playing"
            self._loading = True
        self._send_command("loadfile", url_override or track.url)

    def pause_resume(self) -> None:
        with self._lock:
            if self._state not in ("playing", "paused"):
                return
        self._send_command("cycle", "pause")

    def stop(self) -> None:
        self._send_command("stop")
        with self._lock:
            self._state = "stopped"
            self._position = 0.0

    def seek(self, seconds: int) -> None:
        with self._lock:
            if self._state == "stopped":
                return
        self._send_command("seek", seconds, "relative")

    def set_volume(self, volume: float) -> None:
        """Volume from 0.0 to 1.0."""
        with self._lock:
            self._volume = volume
            self._last_vol_change = time.time()
        self._send_command("set_property", "volume", volume * 100)

    def quit(self) -> None:
        self._stop_threads.set()
        try:
            if self._sock:
                self._send_command("quit")
                self._sock.close()
                self._sock = None
        except Exception:
            pass
        if self._proc:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            except Exception:
                pass
        if os.path.exists(self._sock_path):
            os.unlink(self._sock_path)

    def set_on_end(self, callback: Callable[[], None]) -> None:
        self._on_end = callback

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def position(self) -> float:
        with self._lock:
            return self._position

    @property
    def duration(self) -> float:
        with self._lock:
            return self._duration

    @property
    def current_track(self) -> Optional[Track]:
        with self._lock:
            return self._current_track

    @property
    def volume(self) -> float:
        with self._lock:
            return self._volume

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            err = self._last_error
            self._last_error = None
            return err

    # ------------------------------------------------------------------ #
    # IPC                                                                  #
    # ------------------------------------------------------------------ #

    def _send_command(self, *args) -> None:
        if not self._sock:
            return
        with self._lock:
            self._req_id += 1
            payload = json.dumps({"command": list(args), "request_id": self._req_id}) + "\n"
        try:
            self._sock.sendall(payload.encode())
        except (OSError, BrokenPipeError):
            pass

    def _event_reader(self) -> None:
        buf = b""
        while not self._stop_threads.is_set():
            if not self._sock:
                break
            try:
                chunk = self._sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
            except socket.timeout:
                continue
            except OSError:
                break

            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    obj = json.loads(line.decode())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                self._handle_event(obj)

    def _handle_event(self, obj: dict) -> None:
        event = obj.get("event")

        if event == "property-change":
            name = obj.get("name")
            data = obj.get("data")
            if name == "time-pos" and isinstance(data, (int, float)):
                with self._lock:
                    self._position = float(data)
            elif name == "duration" and isinstance(data, (int, float)):
                with self._lock:
                    self._duration = float(data)
            elif name == "pause" and isinstance(data, bool):
                with self._lock:
                    if self._state != "stopped":
                        self._state = "paused" if data else "playing"
            elif name == "volume" and isinstance(data, (int, float)):
                with self._lock:
                    if time.time() - self._last_vol_change > 0.5:
                        self._volume = data / 100.0

        elif event == "file-loaded":
            with self._lock:
                self._loading = False

        elif event == "end-file":
            reason = obj.get("reason")
            call_on_end = False
            with self._lock:
                if self._loading and reason != "error":
                    # Old track ended because a new one was loaded; keep playing state.
                    pass
                else:
                    self._loading = False
                    self._state = "stopped"
                    self._position = 0.0
                    if reason == "error":
                        self._last_error = "Playback error (check internet/URL)"
                    call_on_end = True
            if call_on_end and self._on_end:
                self._on_end()

    # ------------------------------------------------------------------ #

    @staticmethod
    def _find_cookies() -> Optional[str]:
        path = os.path.join(ROOT_DIR, "cookies.txt")
        if not os.path.isfile(path):
            return None
        with open(path, "r", errors="ignore") as f:
            first_line = f.readline().strip()
        if not first_line.startswith("# Netscape HTTP Cookie File"):
            return None
        return path
