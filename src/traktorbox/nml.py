"""Traktor collection.nml: path encoding, merge of rekordbox data, serialization and verification.

Edits are made in place on the lxml tree so Traktor's own data (AUDIO_ID, analysis, unknown
attributes) survives untouched.
"""
from __future__ import annotations

import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from lxml import etree

from .model import Grid, Library, Playlist, Track

ROOT_FOLDER = "rekordbox"
BOOT_VOLUME = "Macintosh HD"

# Measured on Traktor 4.5.1 vs rekordbox 7 (median over 1,055 MP3 beatgrids; research spike
# in git history at c41a89d) and confirmed by ear: Traktor positions on MP3s sit ~28 ms later than rekordbox's.
MP3_OFFSET_MS = 28.0

# rekordbox djmdCue.Kind -> Traktor HOTCUE slot. rekordbox skips 4: A,B,C = 1,2,3; D..H = 5..9.
KIND_TO_SLOT = {1: 0, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4, 7: 5, 8: 6, 9: 7}

# Traktor MUSICAL_KEY VALUE: 0..11 = C..B major, 12..23 = C..B minor.
NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_ALIASES = {"C#": "Db", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb"}
# Camelot number -> (minor root for "A", major root for "B")
_CAMELOT = {1: ("Ab", "B"), 2: ("Eb", "F#"), 3: ("Bb", "Db"), 4: ("F", "Ab"), 5: ("C", "Eb"), 6: ("G", "Bb"),
            7: ("D", "F"), 8: ("A", "C"), 9: ("E", "G"), 10: ("B", "D"), 11: ("F#", "A"), 12: ("Db", "E")}

CUE, LOOP, GRID = 0, 5, 4


# --- paths -----------------------------------------------------------------------------------

def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def _enc(name: str) -> str:
    # macOS allows ":" in POSIX names (Finder shows it as "/"). Traktor writes that Finder "/"
    # escaped as "//", since "/:" is its path separator. Verified on Traktor 4.5.1:
    # "Bremer:McCoy - Harmoni.mp3" is stored as FILE="Bremer//McCoy - Harmoni.mp3".
    return name.replace(":", "//")


def _dec(name: str) -> str:
    return name.replace("//", ":")


def split_location(path: str) -> tuple[str, str, str]:
    """Absolute macOS path -> (VOLUME, DIR, FILE) in NML encoding ("/:" separators)."""
    parts = path.split("/")
    if path.startswith("/Volumes/"):
        volume, dirs = parts[2], parts[3:-1]
    else:
        volume, dirs = BOOT_VOLUME, parts[1:-1]
    return volume, "/:" + "".join(f"{_enc(p)}/:" for p in dirs), _enc(parts[-1])


def primary_key(path: str) -> str:
    volume, d, f = split_location(path)
    return volume + d + f


def entry_key(entry) -> str:
    """The PRIMARYKEY Traktor uses for an existing entry, taken verbatim from its LOCATION."""
    loc = entry.find("LOCATION")
    return loc.get("VOLUME", "") + loc.get("DIR", "") + loc.get("FILE", "")


def entry_path(entry) -> str | None:
    loc = entry.find("LOCATION")
    if loc is None:
        return None
    dirs = [_dec(c) for c in loc.get("DIR", "").split("/:") if c]
    p = "/" + "".join(f"{c}/" for c in dirs) + _dec(loc.get("FILE", ""))
    volume = loc.get("VOLUME", "")
    if volume and volume != BOOT_VOLUME and not volume.startswith("/"):
        p = f"/Volumes/{volume}{p}"
    return nfc(p)


def match_key(path: str) -> str:
    """APFS/HFS+ volumes are case-insensitive by default: "AIR - x.mp3" and "Air - x.mp3" are one file."""
    return nfc(path).casefold()


def traktor_key(name: str) -> int | None:
    n = (name or "").strip()
    if not n:
        return None
    if n[:-1].isdigit() and n[-1] in "AB" and int(n[:-1]) in _CAMELOT:
        minor_root, major_root = _CAMELOT[int(n[:-1])]
        return NOTES.index(minor_root) + 12 if n[-1] == "A" else NOTES.index(major_root)
    minor = n.endswith("m")
    root = _ALIASES.get(n[:-1] if minor else n, n[:-1] if minor else n)
    if root not in NOTES:
        return None
    return NOTES.index(root) + (12 if minor else 0)


def offset_for(path: str) -> float:
    return MP3_OFFSET_MS if path.lower().endswith(".mp3") else 0.0


# --- element builders ------------------------------------------------------------------------

def _sub(parent, tag, **attrs):
    el = etree.SubElement(parent, tag)
    for k, v in attrs.items():
        if v not in (None, ""):
            el.set(k, str(v))
    el.tail = "\n"
    return el


def _cue(parent, *, name, ctype, start, length=0.0, hotcue=-1):
    return _sub(parent, "CUE_V2", NAME=name or "n.n.", DISPL_ORDER="0", TYPE=ctype,
                START=f"{start:.6f}", LEN=f"{length:.6f}", REPEATS="-1", HOTCUE=hotcue)


def _add_cues(entry, track: Track) -> int:
    offset = offset_for(track.path)
    used: set[int] = set()
    n = 0
    for q in sorted(track.cues, key=lambda q: (q.kind, q.start_ms)):
        slot = KIND_TO_SLOT.get(q.kind, -1)
        if slot in used:
            slot = -1  # collision (e.g. Kind 4 and 5 both present) -> keep as a memory cue
        if slot >= 0:
            used.add(slot)
        is_loop = q.end_ms is not None
        _cue(entry, name=q.name, ctype=LOOP if is_loop else CUE, start=q.start_ms + offset,
             length=(q.end_ms - q.start_ms) if is_loop else 0.0, hotcue=slot)
        n += 1
    return n


def _new_entry(track: Track, grid: Grid | None, today: date):
    d = f"{today.year}/{today.month}/{today.day}"
    e = etree.Element("ENTRY", MODIFIED_DATE=d)
    e.set("TITLE", track.title or track.path.rsplit("/", 1)[-1])
    if track.artist:
        e.set("ARTIST", track.artist)
    volume, dirs, fname = split_location(track.path)
    _sub(e, "LOCATION", DIR=dirs, FILE=fname, VOLUME=volume, VOLUMEID=volume)
    if track.album:
        _sub(e, "ALBUM", TITLE=track.album)
    _sub(e, "MODIFICATION_INFO", AUTHOR_TYPE="user")
    _sub(e, "INFO", BITRATE=track.bitrate_kbps * 1000 or None, GENRE=track.genre, LABEL=track.label,
         COMMENT=track.comment, KEY=track.key, RANKING=track.rating * 51 or None,
         PLAYTIME=track.length_s or None, IMPORT_DATE=d)
    bpm = grid.bpm if grid else track.bpm
    if bpm:
        _sub(e, "TEMPO", BPM=f"{bpm:.6f}", BPM_QUALITY="100.000000")
    k = traktor_key(track.key)
    if k is not None:
        _sub(e, "MUSICAL_KEY", VALUE=k)
    _add_cues(e, track)
    if grid is not None:
        g = _cue(e, name="AutoGrid", ctype=GRID, start=grid.first_beat_ms + offset_for(track.path))
        _sub(g, "GRID", BPM=f"{grid.bpm:.6f}")
    return e


# --- merge -----------------------------------------------------------------------------------

@dataclass
class MergeResult:
    tree: etree._ElementTree
    stats: Counter = field(default_factory=Counter)


def load(path) -> etree._ElementTree:
    return etree.parse(str(path), etree.XMLParser(huge_tree=True))


def merge(tree, lib: Library, grid_for: Callable[[Track], Grid | None] = lambda t: None,
          today: date | None = None) -> MergeResult:
    """Merge rekordbox `lib` into a parsed collection.nml `tree` (modified in place).

    * Tracks are matched by absolute path. Unknown tracks become new entries.
    * Existing entries keep Traktor's analysis; rekordbox cues are added only if the entry has
      no non-grid cues yet (so re-running never duplicates cues and never clobbers Traktor edits).
    * Playlists are mirrored under a top-level "rekordbox" folder, replaced on every run.
    """
    today = today or date.today()
    res = MergeResult(tree)
    root = tree.getroot()
    coll = root.find("COLLECTION")
    entries = {}
    for e in coll.findall("ENTRY"):
        p = entry_path(e)
        if p:
            entries.setdefault(match_key(p), e)

    for t in lib.tracks.values():
        e = entries.get(match_key(t.path))
        if e is None:
            e = _new_entry(t, grid_for(t), today)
            coll.append(e)
            e.tail = "\n"
            entries[match_key(t.path)] = e
            res.stats["tracks added"] += 1
            continue
        if not t.cues:
            continue
        if any(q.get("TYPE") != str(GRID) for q in e.findall("CUE_V2")):
            res.stats["tracks with cues already in Traktor (left alone)"] += 1
        else:
            _add_cues(e, t)
            res.stats["tracks given rekordbox cues"] += 1
    coll.set("ENTRIES", str(len(coll.findall("ENTRY"))))

    key_by_id = {t.id: entry_key(entries[match_key(t.path)]) for t in lib.tracks.values()}
    root_sub = root.find("PLAYLISTS/NODE/SUBNODES")
    for old in root_sub.findall("NODE"):
        if old.get("TYPE") == "FOLDER" and old.get("NAME") == ROOT_FOLDER:
            root_sub.remove(old)
    folder = _sub(root_sub, "NODE", TYPE="FOLDER", NAME=ROOT_FOLDER)
    _playlist_nodes(folder, lib.playlists, key_by_id, res.stats)
    root_sub.set("COUNT", str(len(root_sub.findall("NODE"))))
    return res


def _playlist_nodes(parent, playlists: list[Playlist], key_by_id, stats):
    subnodes = _sub(parent, "SUBNODES", COUNT=len(playlists))
    for p in playlists:
        if p.is_folder:
            node = _sub(subnodes, "NODE", TYPE="FOLDER", NAME=p.name)
            _playlist_nodes(node, p.children, key_by_id, stats)
            continue
        node = _sub(subnodes, "NODE", TYPE="PLAYLIST", NAME=p.name)
        pks = []
        for tid in p.track_ids:
            pk = key_by_id.get(tid)
            if pk:
                pks.append(pk)
            else:
                stats["playlist entries skipped (file not on disk)"] += 1
        # Stable UUID per playlist path so re-runs don't churn Traktor's playlist identity.
        uid = uuid.uuid5(uuid.NAMESPACE_URL, "traktorbox:" + "/".join(_node_path(node))).hex
        pl = _sub(node, "PLAYLIST", ENTRIES=len(pks), TYPE="LIST", UUID=uid)
        for pk in pks:
            _sub(_sub(pl, "ENTRY"), "PRIMARYKEY", TYPE="TRACK", KEY=pk)
        stats["playlists synced"] += 1


def _node_path(node) -> list[str]:
    names = []
    while node is not None:
        if node.tag == "NODE":
            names.append(node.get("NAME", ""))
        node = node.getparent()
    return list(reversed(names))


# --- output ----------------------------------------------------------------------------------

PROLOG = b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n'


def serialize(tree) -> bytes:
    """Serialize the way Traktor writes: its exact prolog and no self-closing tags."""
    for el in tree.iter():
        if el.text is None and len(el) == 0:
            el.text = ""
    return PROLOG + etree.tostring(tree.getroot(), encoding="UTF-8") + b"\n"


# --- verification ----------------------------------------------------------------------------

class VerificationError(Exception):
    pass


def _c14n(el) -> bytes:
    return etree.tostring(el, method="c14n")


def verify(before, after_bytes: bytes) -> Counter:
    """Check that `after` only adds to `before`. Raises VerificationError otherwise.

    Allowed: new ENTRYs; CUE_V2 appended to an existing ENTRY; the top-level "rekordbox"
    playlist folder replaced. Everything else must be identical (canonical XML).
    """
    after = etree.fromstring(after_bytes, etree.XMLParser(huge_tree=True))
    problems: list[str] = []
    c = Counter()
    a_entries = {entry_path(e): e for e in before.getroot().find("COLLECTION")}
    b_entries = {entry_path(e): e for e in after.find("COLLECTION")}
    for p, e in a_entries.items():
        o = b_entries.get(p)
        if o is None:
            problems.append(f"entry missing: {p}")
            continue
        if _c14n(e) == _c14n(o):
            c["entries unchanged"] += 1
            continue
        trimmed = etree.fromstring(etree.tostring(o))
        for q in trimmed.findall("CUE_V2")[len(e.findall("CUE_V2")):]:
            trimmed.remove(q)
        if _c14n(trimmed) == _c14n(e):
            c["entries with cues added"] += 1
        else:
            problems.append(f"entry changed beyond added cues: {p}")
    c["entries added"] = len(set(b_entries) - set(a_entries))

    def others(root):
        return [_c14n(n) for n in root.find("PLAYLISTS/NODE/SUBNODES").findall("NODE")
                if not (n.get("TYPE") == "FOLDER" and n.get("NAME") == ROOT_FOLDER)]

    if others(before.getroot()) != others(after):
        problems.append("Traktor's own playlists changed")
    for tag in ("HEAD", "SETS", "INDEXING"):
        x, y = before.getroot().find(tag), after.find(tag)
        if (x is None) != (y is None) or (x is not None and _c14n(x) != _c14n(y)):
            problems.append(f"<{tag}> changed")

    keys = {entry_key(e) for e in after.find("COLLECTION")}
    for folder in after.find("PLAYLISTS/NODE/SUBNODES").findall("NODE"):
        if folder.get("NAME") == ROOT_FOLDER:
            for pk in folder.iter("PRIMARYKEY"):
                if pk.get("KEY") not in keys:
                    problems.append(f"playlist points at unknown track: {pk.get('KEY')}")
    if problems:
        raise VerificationError("\n".join(problems[:20]) + (f"\n… and {len(problems) - 20} more" if len(problems) > 20 else ""))
    return c
