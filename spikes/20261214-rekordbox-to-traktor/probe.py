"""Read-only probe: compare rekordbox master.db against Traktor collection.nml.

Reports path overlap, cue/hotcue counts, beatgrid availability and playlist structure.
Never writes to either library.
"""
import sys
import unicodedata
import warnings
from collections import Counter
from pathlib import Path

from lxml import etree
from pyrekordbox import MasterDatabase

warnings.filterwarnings("ignore")

NML = Path.home() / "Documents/Native Instruments/Traktor 4.5.1/collection.nml"


def norm(p: str) -> str:
    return unicodedata.normalize("NFC", p)


def nml_path(loc) -> str:
    # DIR="/:Users/:shyam/:Music/:" FILE="x.mp3" VOLUME="Macintosh HD"
    d = loc.get("DIR", "").replace("/:", "/")
    vol = loc.get("VOLUME", "")
    p = d + loc.get("FILE", "")
    if vol and vol != "Macintosh HD" and not vol.startswith("/"):
        p = f"/Volumes/{vol}{p}"
    return norm(p)


def main():
    tree = etree.parse(str(NML))
    t_paths = {nml_path(e.find("LOCATION")): e for e in tree.iter("ENTRY") if e.find("LOCATION") is not None}
    print(f"Traktor collection entries: {len(t_paths)}")
    t_vols = Counter(e.find("LOCATION").get("VOLUME") for e in t_paths.values())
    print(f"  volumes: {dict(t_vols)}")

    db = MasterDatabase()
    contents = list(db.get_content())
    rb = {}
    for c in contents:
        if c.FolderPath:
            rb[norm(c.FolderPath)] = c
    print(f"\nrekordbox content rows: {len(contents)} (with path: {len(rb)})")
    missing_files = [p for p in rb if not Path(p).exists()]
    print(f"  rekordbox paths missing on disk: {len(missing_files)}")
    for p in missing_files[:5]:
        print("    ", p)

    both = set(rb) & set(t_paths)
    print(f"\nOverlap (same absolute path): {len(both)}")
    print(f"  only in rekordbox: {len(set(rb) - set(t_paths))}")
    print(f"  only in Traktor:   {len(set(t_paths) - set(rb))}")
    roots = Counter("/".join(p.split("/")[:6]) for p in rb)
    print("  rekordbox top folders:", roots.most_common(6))

    # Cues
    cue_kind = Counter()
    tracks_with_hot = tracks_with_mem = 0
    for c in rb.values():
        cues = list(c.Cues)
        hot = [q for q in cues if q.Kind and q.Kind > 0]
        mem = [q for q in cues if not q.Kind]
        tracks_with_hot += bool(hot)
        tracks_with_mem += bool(mem)
        for q in cues:
            cue_kind[(q.Kind, "loop" if (q.OutMsec or -1) > 0 else "cue")] += 1
    print(f"\nrekordbox tracks with hotcues: {tracks_with_hot}, with memory cues: {tracks_with_mem}")
    print("  cue (Kind, type) counts:", dict(cue_kind))

    # Beatgrid availability via ANLZ
    sample = next((c for c in rb.values() if list(c.Cues)), next(iter(rb.values())))
    print(f"\nSample track: {sample.Artist.Name if sample.Artist else ''} - {sample.Title}")
    try:
        anlz = db.read_anlz_files(sample)
        for path, f in anlz.items():
            tags = [t.type for t in f.tags]
            print(f"  ANLZ {Path(path).name}: {tags}")
            if "PQTZ" in tags:
                bg = f.get("beat_grid")
                beats, bpms, times = bg
                print(f"    beats={len(times)} first_beat_ms={times[0]*1000:.1f} bpm range={min(bpms):.2f}-{max(bpms):.2f}")
    except Exception as e:  # noqa: BLE001
        print("  ANLZ read failed:", e)
    for q in sample.Cues:
        print(f"  cue Kind={q.Kind} In={q.InMsec}ms Out={q.OutMsec} Comment={q.Comment!r} Color={q.ColorTableIndex}")

    # Variable-tempo grids are the hard case for Traktor (single anchor + BPM).
    var = checked = 0
    for c in list(rb.values())[:300]:
        try:
            for f in db.read_anlz_files(c).values():
                if f.get("beat_grid") is not None:
                    _, bpms, _ = f.get("beat_grid")
                    checked += 1
                    var += (max(bpms) - min(bpms)) > 0.05
                    break
        except Exception:  # noqa: BLE001
            pass
    print(f"\nBeatgrids checked (first 300 tracks): {checked}, variable-tempo: {var}")

    # Playlists
    pls = list(db.get_playlist())
    attr = Counter(p.Attribute for p in pls)
    print(f"\nrekordbox playlists: {len(pls)} (Attribute counts 0=list 1=folder 4=smart: {dict(attr)})")
    t_pl = [n.get("NAME") for n in tree.iter("NODE") if n.get("TYPE") == "PLAYLIST"]
    print(f"Traktor playlists: {t_pl}")


if __name__ == "__main__":
    sys.exit(main())
