import curses
import os
import queue
import sys
import threading
from enum import Enum, auto
from typing import Optional

from ytune.core import downloader, youtube
from ytune.core.player import Player, PlayerError
from ytune.core.queue import Queue
from ytune.core.youtube import Track, YouTubeSearchError
from ytune.data import library, settings


class UIMode(Enum):
    SEARCH = auto()
    BROWSE = auto()
    QUEUE = auto()


C_DEFAULT = 1
C_SEARCH_ACTIVE = 2
C_SELECTED = 3
C_NOW_PLAYING = 4
C_PROGRESS = 5
C_META = 6
C_ERROR = 7
C_HELP = 8
C_TITLE = 9

SPINNER = ["|", "/", "-", "\\"]
SEARCH_BAR_HEIGHT = 3
NOW_PLAYING_HEIGHT = 3
HELP_BAR_HEIGHT = 1


class App:
    def __init__(self, player: Player, app_settings: dict):
        self.player = player
        self.settings = app_settings
        self.mode = UIMode.SEARCH
        self.query = ""
        self.cursor_pos = 0
        self.results: list[Track] = []
        self.selected_idx = 0
        self.scroll_offset = 0
        self.is_searching = False
        self.search_error: Optional[str] = None
        self.status_msg = ""
        self._search_queue: queue.Queue = queue.Queue()
        self._playback_queue: queue.Queue = queue.Queue()
        self._spinner_tick = 0

        self.queue = Queue()
        self._queue_selected = 0
        self._queue_scroll = 0
        self._playing_from_queue = False
        self._show_help = True

    def run(self) -> None:
        curses.wrapper(self._main)

    # ------------------------------------------------------------------ #
    # Setup                                                                #
    # ------------------------------------------------------------------ #

    def _main(self, stdscr: "curses.window") -> None:
        self._init_colors()
        curses.curs_set(0)
        curses.halfdelay(2)

        self.player.set_on_end(lambda: self._playback_queue.put("end"))

        try:
            while True:
                rows, cols = stdscr.getmaxyx()
                self._create_windows(stdscr, rows, cols)

                key = stdscr.getch()

                if key == curses.KEY_RESIZE:
                    stdscr.clear()
                    continue

                if key != curses.ERR:
                    if not self._handle_input(key):
                        break

                self._drain_search_queue()
                self._drain_playback_queue()

                player_err = self.player.last_error
                if player_err:
                    self.status_msg = player_err

                self._redraw(rows, cols)
        finally:
            settings.save(self.settings)

    def _init_colors(self) -> None:
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(C_DEFAULT,       curses.COLOR_WHITE,  -1)
        curses.init_pair(C_SEARCH_ACTIVE, curses.COLOR_BLACK,  curses.COLOR_CYAN)
        curses.init_pair(C_SELECTED,      curses.COLOR_BLACK,  curses.COLOR_WHITE)
        curses.init_pair(C_NOW_PLAYING,   curses.COLOR_GREEN,  -1)
        curses.init_pair(C_PROGRESS,      curses.COLOR_YELLOW, -1)
        curses.init_pair(C_META,          curses.COLOR_CYAN,   -1)
        curses.init_pair(C_ERROR,         curses.COLOR_RED,    -1)
        curses.init_pair(C_HELP,          curses.COLOR_WHITE,  -1)
        curses.init_pair(C_TITLE,         curses.COLOR_YELLOW, -1)

    def _create_windows(self, stdscr: "curses.window", rows: int, cols: int) -> None:
        results_height = rows - SEARCH_BAR_HEIGHT - NOW_PLAYING_HEIGHT - HELP_BAR_HEIGHT
        results_height = max(results_height, 1)

        self.win_search  = stdscr.derwin(SEARCH_BAR_HEIGHT,  cols, 0, 0)
        self.win_results = stdscr.derwin(results_height,     cols, SEARCH_BAR_HEIGHT, 0)
        self.win_nowplay = stdscr.derwin(NOW_PLAYING_HEIGHT, cols, SEARCH_BAR_HEIGHT + results_height, 0)
        self.win_help    = stdscr.derwin(HELP_BAR_HEIGHT,    cols, rows - HELP_BAR_HEIGHT, 0)

    # ------------------------------------------------------------------ #
    # Input                                                                #
    # ------------------------------------------------------------------ #

    def _handle_input(self, key: int) -> bool:
        if self.mode == UIMode.SEARCH:
            return self._handle_search_input(key)
        elif self.mode == UIMode.BROWSE:
            return self._handle_browse_input(key)
        return self._handle_queue_input(key)

    def _handle_search_input(self, key: int) -> bool:
        if key == ord("q") and not self.query:
            return False
        if key == ord("?"):
            self._show_help = not self._show_help
        elif key == 27:
            self.query = ""
            self.cursor_pos = 0
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            if self.cursor_pos > 0:
                self.query = self.query[: self.cursor_pos - 1] + self.query[self.cursor_pos :]
                self.cursor_pos -= 1
        elif key == curses.KEY_DC:
            if self.cursor_pos < len(self.query):
                self.query = self.query[: self.cursor_pos] + self.query[self.cursor_pos + 1 :]
        elif key == curses.KEY_LEFT:
            self.cursor_pos = max(0, self.cursor_pos - 1)
        elif key == curses.KEY_RIGHT:
            self.cursor_pos = min(len(self.query), self.cursor_pos + 1)
        elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER):
            if self.query.strip():
                self._start_search()
        elif key in (ord("\t"), curses.KEY_DOWN):
            if self.results:
                self.mode = UIMode.BROWSE
        elif key in (ord("+"), ord("=")):
            self._adjust_volume(0.05)
        elif key == ord("-"):
            self._adjust_volume(-0.05)
        elif 32 <= key <= 126:
            self.query = self.query[: self.cursor_pos] + chr(key) + self.query[self.cursor_pos :]
            self.cursor_pos += 1
        return True

    def _handle_browse_input(self, key: int) -> bool:
        if key == ord("q"):
            return False
        elif key == ord("?"):
            self._show_help = not self._show_help
        elif key == 27:
            return False
        elif key in (curses.KEY_UP, ord("k")):
            self._move_selection(-1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self._move_selection(1)
        elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER, ord(" ")):
            if self.results:
                self._play_track(self.results[self.selected_idx])
                self._playing_from_queue = False
        elif key == ord("p"):
            self.player.pause_resume()
        elif key == ord("s"):
            self.player.stop()
        elif key == curses.KEY_LEFT:
            self.player.seek(-10)
        elif key == curses.KEY_RIGHT:
            self.player.seek(10)
        elif key == ord("a"):
            if self.results:
                track = self.results[self.selected_idx]
                self.queue.add(track)
                self.status_msg = f"Added: {track.title[:35]}"
        elif key == ord("l"):
            self.mode = UIMode.QUEUE
            self._queue_selected = max(0, self.queue.pos)
            self._queue_scroll = 0
        elif key == ord("d"):
            if self.results:
                self._start_download(self.results[self.selected_idx])
        elif key == ord("/"):
            self.mode = UIMode.SEARCH
        elif key in (ord("+"), ord("=")):
            self._adjust_volume(0.05)
        elif key == ord("-"):
            self._adjust_volume(-0.05)
        return True

    def _handle_queue_input(self, key: int) -> bool:
        if key == ord("q"):
            return False
        elif key == ord("?"):
            self._show_help = not self._show_help
        elif key in (27, ord("l")):
            self.mode = UIMode.BROWSE if self.results else UIMode.SEARCH
        elif key in (curses.KEY_UP, ord("k")):
            self._move_queue_selection(-1)
        elif key in (curses.KEY_DOWN, ord("j")):
            self._move_queue_selection(1)
        elif key in (ord("\n"), ord("\r"), curses.KEY_ENTER, ord(" ")):
            track = self.queue.play_at(self._queue_selected)
            if track:
                self._play_track(track)
                self._playing_from_queue = True
        elif key == ord("d"):
            self._remove_from_queue(self._queue_selected)
        elif key == ord("c"):
            self.queue.clear()
            self._playing_from_queue = False
            self._queue_selected = 0
            self.status_msg = "Queue cleared"
        elif key == ord("/"):
            self.mode = UIMode.SEARCH
        elif key in (ord("+"), ord("=")):
            self._adjust_volume(0.05)
        elif key == ord("-"):
            self._adjust_volume(-0.05)
        return True

    def _adjust_volume(self, delta: float) -> None:
        new_vol = max(0.0, min(2.0, self.player.volume + delta))
        self.player.set_volume(new_vol)
        self.settings["volume"] = new_vol
        self.status_msg = f"Volume: {int(new_vol * 100)}%"

    def _move_selection(self, delta: int) -> None:
        if not self.results:
            return
        self.selected_idx = max(0, min(len(self.results) - 1, self.selected_idx + delta))
        visible = self._visible_results_count()
        if self.selected_idx < self.scroll_offset:
            self.scroll_offset = self.selected_idx
        elif self.selected_idx >= self.scroll_offset + visible:
            self.scroll_offset = self.selected_idx - visible + 1

    def _move_queue_selection(self, delta: int) -> None:
        if self.queue.is_empty:
            return
        self._queue_selected = max(0, min(len(self.queue) - 1, self._queue_selected + delta))
        visible = max(1, self._visible_results_count() - 1)  # -1 for header row
        if self._queue_selected < self._queue_scroll:
            self._queue_scroll = self._queue_selected
        elif self._queue_selected >= self._queue_scroll + visible:
            self._queue_scroll = self._queue_selected - visible + 1

    def _remove_from_queue(self, index: int) -> None:
        self.queue.remove(index)
        self._queue_selected = max(0, min(len(self.queue) - 1, self._queue_selected))
        if self.queue.is_empty:
            self._playing_from_queue = False

    def _visible_results_count(self) -> int:
        try:
            return self.win_results.getmaxyx()[0]
        except Exception:
            return 10

    def _play_track(self, track: Track) -> None:
        local = library.get_path(track.url)
        self.player.play(track, url_override=local)
        if local:
            self.status_msg = f"Local: {os.path.basename(local)}"

    # ------------------------------------------------------------------ #
    # Search                                                               #
    # ------------------------------------------------------------------ #

    def _start_search(self) -> None:
        if self.is_searching:
            return
        self.is_searching = True
        self.search_error = None
        self.results = []
        self.selected_idx = 0
        self.scroll_offset = 0
        query = self.query.strip()

        def worker():
            try:
                max_results = self.settings.get("max_search_results", 20)
                tracks = youtube.search(query, max_results=max_results)
                self._search_queue.put((tracks, None))
            except YouTubeSearchError as e:
                self._search_queue.put(([], str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _drain_search_queue(self) -> None:
        try:
            tracks, error = self._search_queue.get_nowait()
        except queue.Empty:
            return
        self.is_searching = False
        self.search_error = error
        self.results = tracks
        self.selected_idx = 0
        self.scroll_offset = 0
        if tracks:
            self.mode = UIMode.BROWSE

    def _drain_playback_queue(self) -> None:
        try:
            self._playback_queue.get_nowait()
        except queue.Empty:
            return
        next_track = self.queue.advance()
        if next_track:
            self._play_track(next_track)
            self._playing_from_queue = True
        else:
            self._playing_from_queue = False

    # ------------------------------------------------------------------ #
    # Download                                                             #
    # ------------------------------------------------------------------ #

    def _start_download(self, track: Track) -> None:
        if not self.settings.get("save_local", True):
            self.status_msg = "Download disabled in settings"
            return
        if library.contains(track.url):
            self.status_msg = "Already in library"
            return

        def worker():
            self.status_msg = f"Downloading: {track.title[:40]}..."
            path = downloader.download(track, self.settings)
            if path:
                library.add(
                    track.title, track.url, track.channel,
                    track.duration, path, self.settings.get("audio_format", "mp3"),
                )
                self.status_msg = f"Saved: {os.path.basename(path)}"
            else:
                self.status_msg = "Download failed"

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------ #
    # Rendering                                                            #
    # ------------------------------------------------------------------ #

    def _redraw(self, rows: int, cols: int) -> None:
        self._draw_search_bar(cols)
        self._draw_results(cols)
        self._draw_now_playing(cols)
        self._draw_help_bar(cols)
        curses.doupdate()

    def _draw_search_bar(self, cols: int) -> None:
        w = self.win_search
        w.erase()
        active = self.mode == UIMode.SEARCH

        title = " ytune "
        border_fill = "─" * ((cols - len(title) - 2) // 2)
        top_line = f"╭{border_fill}{title}{border_fill}"
        try:
            w.addstr(0, 0, top_line[: cols - 1], curses.color_pair(C_TITLE) | curses.A_BOLD)
        except curses.error:
            pass

        spinner_char = SPINNER[self._spinner_tick % 4] if self.is_searching else " "
        if self.is_searching:
            self._spinner_tick += 1
        prefix = " Search: "
        max_query_width = max(1, cols - len(prefix) - 4)
        if len(self.query) > max_query_width:
            offset = len(self.query) - max_query_width
            display_query = self.query[offset:]
            cursor_in_display = self.cursor_pos - offset
        else:
            display_query = self.query
            cursor_in_display = self.cursor_pos
        cursor_in_display = max(0, min(cursor_in_display, len(display_query)))

        attr = curses.color_pair(C_SEARCH_ACTIVE) if active else curses.color_pair(C_DEFAULT)
        try:
            w.addstr(1, 0, prefix, attr | curses.A_BOLD)
            w.addstr(1, len(prefix), display_query[:max_query_width], attr)
        except curses.error:
            pass
        if active:
            cursor_x = len(prefix) + cursor_in_display
            if cursor_x < cols - 2:
                char_at_cursor = display_query[cursor_in_display] if cursor_in_display < len(display_query) else " "
                try:
                    w.addstr(1, cursor_x, char_at_cursor, attr | curses.A_REVERSE)
                except curses.error:
                    pass
        try:
            w.addstr(1, cols - 3, spinner_char, curses.color_pair(C_META))
        except curses.error:
            pass

        try:
            if self.search_error:
                w.addstr(2, 0, f" {self.search_error}"[:cols - 1], curses.color_pair(C_ERROR))
            else:
                hint = " ↓/Tab=browse  Enter=search" if active else " /=search  ↑↓=navigate  Enter=play"
                w.addstr(2, 0, hint[:cols - 1], curses.color_pair(C_META))
        except curses.error:
            pass

        w.noutrefresh()

    def _draw_results(self, cols: int) -> None:
        if self.mode == UIMode.QUEUE:
            self._draw_queue(cols)
            return

        w = self.win_results
        w.erase()
        visible = w.getmaxyx()[0]

        if self.is_searching:
            w.addstr(0, 0, "  Searching..."[:cols - 1], curses.color_pair(C_META))
            w.noutrefresh()
            return

        if not self.results:
            hint = "  Type a query and press Enter to search" if not self.search_error else ""
            if hint:
                w.addstr(0, 0, hint[:cols - 1], curses.color_pair(C_META))
            w.noutrefresh()
            return

        playing_url = self.player.current_track.url if self.player.current_track else ""

        for row_idx in range(visible):
            track_idx = self.scroll_offset + row_idx
            if track_idx >= len(self.results):
                break
            track = self.results[track_idx]
            is_selected = track_idx == self.selected_idx
            is_playing = track.url == playing_url

            dur = track.duration_str()
            num = f"{track_idx + 1:>2}"
            channel = track.channel[:16] if track.channel else ""
            prefix = "♪" if is_playing else (">" if is_selected else " ")
            max_title = max(1, cols - 12 - len(dur) - len(channel) - 1)
            line = f" {prefix}{num}  {dur}  {track.title[:max_title]:<{max_title}}  {channel}"
            line = line[:cols - 1]
            if is_selected:
                line = line.ljust(cols - 1)

            if is_selected:
                attr = curses.color_pair(C_SELECTED) | curses.A_BOLD
            elif is_playing:
                attr = curses.color_pair(C_NOW_PLAYING) | curses.A_BOLD
            else:
                attr = curses.color_pair(C_DEFAULT)

            try:
                w.addstr(row_idx, 0, line[:cols - 1], attr)
            except curses.error:
                pass

        w.noutrefresh()

    def _draw_queue(self, cols: int) -> None:
        w = self.win_results
        w.erase()
        visible = w.getmaxyx()[0]

        count = len(self.queue)
        header = f"  Queue — {count} track{'s' if count != 1 else ''}  (l/Esc to close)"
        try:
            w.addstr(0, 0, header[:cols - 1], curses.color_pair(C_TITLE) | curses.A_BOLD)
        except curses.error:
            pass

        if self.queue.is_empty:
            try:
                w.addstr(2, 0, "  Empty — press 'a' in browse to add tracks"[:cols - 1], curses.color_pair(C_META))
            except curses.error:
                pass
            w.noutrefresh()
            return

        for row_idx in range(1, visible):
            track_idx = self._queue_scroll + row_idx - 1
            if track_idx >= count:
                break
            track = self.queue.tracks[track_idx]
            is_selected = track_idx == self._queue_selected
            is_playing = track_idx == self.queue.pos and self._playing_from_queue

            dur = track.duration_str()
            num = f"{track_idx + 1:>2}"
            channel = track.channel[:16] if track.channel else ""
            prefix = "♪" if is_playing else (">" if is_selected else " ")
            max_title = max(1, cols - 12 - len(dur) - len(channel) - 1)
            line = f" {prefix}{num}  {dur}  {track.title[:max_title]:<{max_title}}  {channel}"
            line = line[:cols - 1]
            if is_selected:
                line = line.ljust(cols - 1)

            if is_selected:
                attr = curses.color_pair(C_SELECTED) | curses.A_BOLD
            elif is_playing:
                attr = curses.color_pair(C_NOW_PLAYING) | curses.A_BOLD
            else:
                attr = curses.color_pair(C_DEFAULT)

            try:
                w.addstr(row_idx, 0, line[:cols - 1], attr)
            except curses.error:
                pass

        w.noutrefresh()

    def _draw_now_playing(self, cols: int) -> None:
        w = self.win_nowplay
        w.erase()
        try:
            w.addstr(0, 0, "─" * (cols - 1), curses.color_pair(C_META))
        except curses.error:
            pass

        state = self.player.state
        track = self.player.current_track

        if state == "stopped" or not track:
            try:
                w.addstr(1, 0, "  No track playing", curses.color_pair(C_META))
            except curses.error:
                pass
            w.noutrefresh()
            return

        icon = "▶" if state == "playing" else "⏸"
        queue_tag = f"  ♫ {self.queue.pos + 1}/{len(self.queue)}" if self._playing_from_queue and not self.queue.is_empty else ""
        try:
            w.addstr(1, 0, f"  {icon}  {track.title}{queue_tag}"[:cols - 4], curses.color_pair(C_NOW_PLAYING) | curses.A_BOLD)
        except curses.error:
            pass

        pos = self.player.position
        dur = self.player.duration
        time_str = f"  {_fmt_time(pos)} / {_fmt_time(dur)}"
        bar_width = cols - len(time_str) - 2
        if bar_width > 4 and dur > 0:
            filled = min(int(bar_width * pos / dur), bar_width)
            bar = "█" * filled + "░" * (bar_width - filled)
            try:
                w.addstr(2, 0, f"  {bar}", curses.color_pair(C_PROGRESS))
                w.addstr(2, 2 + bar_width, time_str, curses.color_pair(C_META))
            except curses.error:
                pass
        else:
            try:
                w.addstr(2, 0, time_str, curses.color_pair(C_META))
            except curses.error:
                pass

        w.noutrefresh()

    def _draw_help_bar(self, cols: int) -> None:
        w = self.win_help
        w.erase()

        if not self._show_help:
            try:
                w.addstr(0, 0, " ? help", curses.color_pair(C_META))
            except curses.error:
                pass
            if self.status_msg:
                msg = f" [{self.status_msg}] "
                try:
                    w.addstr(0, cols - len(msg) - 1, msg, curses.color_pair(C_TITLE))
                except curses.error:
                    pass
            w.noutrefresh()
            return

        if self.mode == UIMode.QUEUE:
            help_text = " ↑↓ Navigate  Enter Play  a Add  d Remove  c Clear  l/Esc Close  ? Help"
        elif self.mode == UIMode.BROWSE:
            help_text = " / Search  ↑↓ Nav  Enter Play  a Queue  l Queue view  p Pause  s Stop  ← → Seek  +- Vol  d Save  ? Help  q Quit"
        else:
            help_text = " ↓/Tab Browse  Enter Search  +- Vol  ? Help  q Quit"

        try:
            w.addstr(0, 0, help_text[:cols - 1], curses.color_pair(C_HELP) | curses.A_DIM)
        except curses.error:
            pass
        if self.status_msg:
            msg = f" [{self.status_msg}] "
            try:
                w.addstr(0, cols - len(msg) - 1, msg, curses.color_pair(C_TITLE))
            except curses.error:
                pass
        w.noutrefresh()


def _fmt_time(seconds: float) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def main() -> None:
    app_settings = settings.load()
    player = Player()
    player.set_volume(app_settings.get("volume", 1.0))
    try:
        player.start()
        App(player, app_settings).run()
    except PlayerError as e:
        print(f"Player error: {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        pass
    finally:
        player.quit()
