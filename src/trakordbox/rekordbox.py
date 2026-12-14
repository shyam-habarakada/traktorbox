"""Read the rekordbox library (master.db + ANLZ files) via pyrekordbox. Read-only."""
from __future__ import annotations

import os
import unicodedata
import warnings
from functools import lru_cache
from pathlib import Path

from .model import Cue, Grid, Library, Playlist, Track


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


@lru_cache(maxsize=None)
def _listdir(d: str) -> dict[str, str]:
    try:
        return {nfc(n).casefold(): nfc(n) for n in os.listdir(d)}
    except OSError:
        return {}


def true_case(path: str) -> str:
    """rekordbox keeps the path it imported; on a case-insensitive volume the file may since have
    been renamed to different case. Return the spelling actually on disk."""
    out = "/"
    for part in path.strip("/").split("/"):
        out = os.path.join(out, _listdir(out).get(part.casefold(), part))
    return out


class RekordboxReader:
    def __init__(self, db=None):
        if db is None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                from pyrekordbox import MasterDatabase

                db = MasterDatabase()
        self.db = db
        self._content = {}

    def load(self) -> Library:
        tracks: dict[str, Track] = {}
        skipped = 0
        for c in self.db.get_content():
            path = nfc(c.FolderPath or "")
            if not path.startswith("/") or not Path(path).is_file():
                skipped += 1
                continue
            path = true_case(path)
            tid = str(c.ID)
            self._content[tid] = c
            tracks[tid] = Track(
                id=tid,
                path=path,
                title=c.Title or "",
                artist=c.ArtistName or "",
                album=c.AlbumName or "",
                genre=c.GenreName or "",
                label=c.LabelName or "",
                comment=c.Commnt or "",
                key=c.KeyName or "",
                bpm=(c.BPM or 0) / 100.0,
                rating=c.Rating or 0,
                bitrate_kbps=c.BitRate or 0,
                length_s=c.Length or 0,
                cues=[
                    Cue(
                        kind=q.Kind or 0,
                        start_ms=float(q.InMsec or 0),
                        end_ms=float(q.OutMsec) if (q.OutMsec or -1) > 0 else None,
                        name=q.Comment or "",
                    )
                    for q in c.Cues
                ],
            )
        return Library(tracks=tracks, playlists=self._playlists(), skipped=skipped)

    def _playlists(self) -> list[Playlist]:
        by_parent: dict[str, list] = {}
        for p in self.db.get_playlist():
            by_parent.setdefault(str(p.ParentID), []).append(p)

        def build(parent_id: str) -> list[Playlist]:
            out = []
            for p in sorted(by_parent.get(parent_id, []), key=lambda p: p.Seq or 0):
                if p.is_smart_playlist:
                    continue  # rekordbox smart lists have no Traktor equivalent yet
                if p.is_folder:
                    out.append(Playlist(name=p.Name, is_folder=True, children=build(str(p.ID))))
                else:
                    songs = sorted(p.Songs, key=lambda s: s.TrackNo or 0)
                    out.append(Playlist(name=p.Name, track_ids=[str(s.ContentID) for s in songs]))
            return out

        return build("root")

    def grid(self, track: Track) -> Grid | None:
        """First beat + BPM from the track's ANLZ beatgrid (PQTZ). Loaded lazily: it's slow."""
        content = self._content.get(track.id)
        if content is None:
            return None
        try:
            files = self.db.read_anlz_files(content).values()
        except Exception:  # noqa: BLE001 - missing/corrupt analysis files are common
            return None
        for f in files:
            bg = f.get("beat_grid")
            if bg is not None and len(bg[1]):
                _, bpms, times = bg
                return Grid(
                    first_beat_ms=float(times[0]) * 1000.0,
                    bpm=float(bpms[0]),
                    variable_tempo=(max(bpms) - min(bpms)) > 0.05,
                )
        return None
