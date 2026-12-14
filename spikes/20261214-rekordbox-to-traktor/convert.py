"""Spike: merge rekordbox (master.db) playlists + cues into a COPY of Traktor's collection.nml.

Never writes to the live Traktor collection or to rekordbox. Output goes to ./output/collection.nml.

Rules (spike defaults, all easy to change):
  * Tracks are matched by absolute file path (files never move).
  * Tracks only in rekordbox (and present on disk) are added as new ENTRYs. Traktor will
    analyse them itself; we seed BPM/key/grid/cues from rekordbox.
  * For tracks in both: Traktor's own analysis (grid, AUDIO_ID, key) is left alone.
    rekordbox hotcues/memory cues are copied only if the Traktor entry has no user cues yet.
  * Playlists: the rekordbox tree is mirrored under a top-level "rekordbox" folder, which is
    replaced wholesale on every run (idempotent). Traktor's own playlists are untouched.
  * Timing: MP3 cue/grid positions get +MP3_OFFSET_MS (measured with offset_check.py).
"""
import argparse
import copy
import shutil
import unicodedata
import uuid
import warnings
from collections import Counter
from datetime import date
from pathlib import Path

from lxml import etree
from pyrekordbox import MasterDatabase

from probe import NML, nml_path

warnings.filterwarnings("ignore")

ROOT_FOLDER = "rekordbox"
MP3_OFFSET_MS = 28.0  # measured median on this library; see README

# rekordbox djmdCue.Kind -> Traktor HOTCUE slot. rekordbox skips 4 (A,B,C = 1,2,3; D..H = 5..9).
KIND_TO_SLOT = {1: 0, 2: 1, 3: 2, 4: 3, 5: 3, 6: 4, 7: 5, 8: 6, 9: 7}

# Traktor MUSICAL_KEY VALUE: 0..11 = C..B major, 12..23 = C..B minor
NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
ALIASES = {"C#": "Db", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb"}
# Camelot number -> root of (minor 'A', major 'B')
CAMELOT = {1: ("Ab", "B"), 2: ("Eb", "F#"), 3: ("Bb", "Db"), 4: ("F", "Ab"), 5: ("C", "Eb"), 6: ("G", "Bb"),
           7: ("D", "F"), 8: ("A", "C"), 9: ("E", "G"), 10: ("B", "D"), 11: ("F#", "A"), 12: ("Db", "E")}


def traktor_key(name: str | None) -> int | None:
    if not name:
        return None
    n = name.strip()
    if n[:-1].isdigit() and n[-1] in "AB":
        minor_root, major_root = CAMELOT[int(n[:-1])]
        return NOTES.index(minor_root) + 12 if n[-1] == "A" else NOTES.index(major_root)
    minor = n.endswith("m")
    root = n[:-1] if minor else n
    root = ALIASES.get(root, root)
    if root not in NOTES:
        return None
    return NOTES.index(root) + (12 if minor else 0)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def split_location(path: str) -> tuple[str, str, str]:
    """Absolute macOS path -> (VOLUME, DIR, FILE) in NML encoding."""
    parts = path.split("/")
    if path.startswith("/Volumes/"):
        volume, dirs = parts[2], parts[3:-1]
    else:
        volume, dirs = "Macintosh HD", parts[1:-1]
    d = "/:" + "".join(f"{p}/:" for p in dirs)
    return volume, d, parts[-1]


def primary_key(path: str) -> str:
    v, d, f = split_location(path)
    return v + d + f


def sub(parent, tag, **attrs):
    el = etree.SubElement(parent, tag)
    for k, v in attrs.items():
        if v is not None:
            el.set(k, str(v))
    el.tail = "\n"
    return el


def cue_el(parent, *, name, ctype, start, length=0.0, hotcue=-1):
    return sub(parent, "CUE_V2", NAME=name or "n.n.", DISPL_ORDER="0", TYPE=str(ctype),
               START=f"{start:.6f}", LEN=f"{length:.6f}", REPEATS="-1", HOTCUE=str(hotcue))


def rb_cues(content, offset):
    """Yield dicts for rekordbox hot/memory cues and loops, positions in Traktor ms."""
    used = set()
    for q in sorted(content.Cues, key=lambda q: (q.Kind or 0, q.InMsec or 0)):
        start = (q.InMsec or 0) + offset
        is_loop = (q.OutMsec or -1) > 0
        slot = KIND_TO_SLOT.get(q.Kind or 0, -1)
        if slot in used:
            slot = -1
        if slot >= 0:
            used.add(slot)
        yield dict(name=q.Comment or "n.n.", ctype=5 if is_loop else 0, start=start,
                   length=(q.OutMsec - q.InMsec) if is_loop else 0.0, hotcue=slot)


def rb_grid(db, content):
    try:
        for f in db.read_anlz_files(content).values():
            bg = f.get("beat_grid")
            if bg is not None and len(bg[1]):
                return bg
    except Exception:  # noqa: BLE001
        pass
    return None


def new_entry(db, c, path, offset, stats):
    e = etree.Element("ENTRY")
    e.text = None
    today = date.today()
    e.set("MODIFIED_DATE", f"{today.year}/{today.month}/{today.day}")
    e.set("TITLE", c.Title or Path(path).stem)
    if c.ArtistName:
        e.set("ARTIST", c.ArtistName)
    v, d, f = split_location(path)
    sub(e, "LOCATION", DIR=d, FILE=f, VOLUME=v, VOLUMEID=v)
    if c.AlbumName:
        sub(e, "ALBUM", TITLE=c.AlbumName)
    sub(e, "MODIFICATION_INFO", AUTHOR_TYPE="user")
    info = sub(e, "INFO", BITRATE=(c.BitRate or 0) * 1000 or None, GENRE=c.GenreName or None,
               LABEL=c.LabelName or None, COMMENT=c.Commnt or None, KEY=c.KeyName or None,
               RANKING=(c.Rating or 0) * 51 or None, PLAYTIME=c.Length or None,
               IMPORT_DATE=f"{today.year}/{today.month}/{today.day}")
    del info  # attributes only
    bpm = (c.BPM or 0) / 100.0
    if bpm:
        sub(e, "TEMPO", BPM=f"{bpm:.6f}", BPM_QUALITY="100.000000")
    k = traktor_key(c.KeyName)
    if k is not None:
        sub(e, "MUSICAL_KEY", VALUE=k)
    for cue in rb_cues(c, offset):
        cue_el(e, **cue)
    grid = rb_grid(db, c)
    if grid is not None:
        _, bpms, times = grid
        if max(bpms) - min(bpms) > 0.05:
            stats["new: variable-tempo grid (anchor only, Traktor will re-grid)"] += 1
        g = cue_el(e, name="AutoGrid", ctype=4, start=times[0] * 1000.0 + offset)
        g.text = None
        sub(g, "GRID", BPM=f"{float(bpms[0]):.6f}")
    return e


def build_playlists(db, path_by_id, valid_keys, stats):
    root = etree.Element("NODE", TYPE="FOLDER", NAME=ROOT_FOLDER)
    by_parent = {}
    for p in db.get_playlist():
        by_parent.setdefault(str(p.ParentID), []).append(p)

    def add(parent_el, parent_id):
        kids = sorted(by_parent.get(parent_id, []), key=lambda p: p.Seq or 0)
        subnodes = sub(parent_el, "SUBNODES", COUNT=len(kids))
        for p in kids:
            if p.is_folder:
                node = sub(subnodes, "NODE", TYPE="FOLDER", NAME=p.Name)
                add(node, str(p.ID))
            elif p.is_smart_playlist:
                stats["smart playlists skipped"] += 1
                continue
            else:
                node = sub(subnodes, "NODE", TYPE="PLAYLIST", NAME=p.Name)
                songs = sorted(p.Songs, key=lambda s: s.TrackNo or 0)
                keys = []
                for s in songs:
                    path = path_by_id.get(str(s.ContentID))
                    k = primary_key(path) if path else None
                    if k in valid_keys:
                        keys.append(k)
                    else:
                        stats["playlist entries dropped (file missing / not local)"] += 1
                pl = sub(node, "PLAYLIST", ENTRIES=len(keys), TYPE="LIST", UUID=uuid.uuid4().hex)
                for k in keys:
                    ent = sub(pl, "ENTRY")
                    sub(ent, "PRIMARYKEY", TYPE="TRACK", KEY=k)
                stats["playlists written"] += 1
        subnodes.set("COUNT", str(len(subnodes)))

    add(root, "root")
    return root


def write_traktor_style(tree, out: Path):
    """Serialize like Traktor does: its exact prolog and no self-closing tags."""
    for el in tree.iter():
        if el.text is None and len(el) == 0:
            el.text = ""
    body = etree.tostring(tree.getroot(), encoding="UTF-8")
    out.write_bytes(b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n' + body + b"\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nml", default=str(NML))
    ap.add_argument("--out", default="output/collection.nml")
    ap.add_argument("--mp3-offset-ms", type=float, default=MP3_OFFSET_MS)
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.nml, out.with_suffix(".original.nml"))  # snapshot of what we started from

    parser = etree.XMLParser(remove_blank_text=False, huge_tree=True)
    tree = etree.parse(args.nml, parser)
    nml = tree.getroot()
    coll = nml.find("COLLECTION")
    entries = {nml_path(e.find("LOCATION")): e for e in coll.findall("ENTRY") if e.find("LOCATION") is not None}

    db = MasterDatabase()
    stats = Counter()
    path_by_id = {}
    for c in db.get_content():
        path = nfc(c.FolderPath or "")
        if not path.startswith("/") or not Path(path).exists():
            stats["rekordbox tracks skipped (not a local file)"] += 1
            continue
        path_by_id[str(c.ID)] = path
        offset = args.mp3_offset_ms if path.lower().endswith(".mp3") else 0.0
        e = entries.get(path)
        if e is None:
            e = new_entry(db, c, path, offset, stats)
            coll.append(e)
            e.tail = "\n"
            entries[path] = e
            stats["new entries added"] += 1
            continue
        has_user_cues = any(q.get("TYPE") != "4" for q in e.findall("CUE_V2"))
        cues = list(rb_cues(c, offset))
        if cues and not has_user_cues:
            for cue in cues:
                cue_el(e, **cue)
            stats["existing entries: cues added"] += 1
        elif cues:
            stats["existing entries: cues skipped (Traktor already has cues)"] += 1
    coll.set("ENTRIES", str(len(coll.findall("ENTRY"))))

    valid_keys = {primary_key(p) for p in entries}
    root_sub = nml.find("PLAYLISTS/NODE/SUBNODES")
    for old in root_sub.findall("NODE"):
        if old.get("NAME") == ROOT_FOLDER and old.get("TYPE") == "FOLDER":
            root_sub.remove(old)
            stats["previous rekordbox folder replaced"] += 1
    root_sub.append(build_playlists(db, path_by_id, valid_keys, stats))
    root_sub.set("COUNT", str(len(root_sub.findall("NODE"))))

    write_traktor_style(tree, out)
    for k, v in sorted(stats.items()):
        print(f"{v:6}  {k}")
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
