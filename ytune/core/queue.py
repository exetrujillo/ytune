from typing import Optional

from ytune.core.youtube import Track


class Queue:
    def __init__(self):
        self._tracks: list[Track] = []
        self._pos: int = -1

    def add(self, track: Track) -> None:
        self._tracks.append(track)

    def advance(self) -> Optional[Track]:
        """Auto-advance after a track ends. Returns next track or None if exhausted."""
        if self._pos + 1 < len(self._tracks):
            self._pos += 1
            return self._tracks[self._pos]
        return None

    def play_at(self, index: int) -> Optional[Track]:
        if 0 <= index < len(self._tracks):
            self._pos = index
            return self._tracks[self._pos]
        return None

    def remove(self, index: int) -> None:
        if 0 <= index < len(self._tracks):
            self._tracks.pop(index)
            if self._pos >= len(self._tracks):
                self._pos = len(self._tracks) - 1

    def clear(self) -> None:
        self._tracks.clear()
        self._pos = -1

    @property
    def tracks(self) -> list[Track]:
        return list(self._tracks)

    @property
    def pos(self) -> int:
        return self._pos

    @property
    def is_empty(self) -> bool:
        return len(self._tracks) == 0

    def __len__(self) -> int:
        return len(self._tracks)
