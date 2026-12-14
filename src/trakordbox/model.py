"""Plain data types for what we read out of rekordbox. Keeps the merge logic DB-free and testable."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Cue:
    kind: int  # rekordbox djmdCue.Kind: 0 = memory cue, 1,2,3,5..9 = hotcue A..H
    start_ms: float
    end_ms: float | None = None  # set for loops
    name: str = ""


@dataclass(frozen=True)
class Grid:
    first_beat_ms: float
    bpm: float
    variable_tempo: bool = False


@dataclass
class Track:
    id: str
    path: str  # absolute, NFC-normalised
    title: str = ""
    artist: str = ""
    album: str = ""
    genre: str = ""
    label: str = ""
    comment: str = ""
    key: str = ""  # rekordbox key name, e.g. "5A" or "Dm"
    bpm: float = 0.0
    rating: int = 0  # 0..5 stars
    bitrate_kbps: int = 0
    length_s: int = 0
    cues: list[Cue] = field(default_factory=list)


@dataclass
class Playlist:
    name: str
    is_folder: bool = False
    track_ids: list[str] = field(default_factory=list)  # in playlist order
    children: list[Playlist] = field(default_factory=list)


@dataclass
class Library:
    tracks: dict[str, Track]  # by rekordbox ID
    playlists: list[Playlist]  # top-level nodes, in rekordbox order
    skipped: int = 0  # rekordbox rows that aren't local files on disk
