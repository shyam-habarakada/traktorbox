"""Measure the timing offset between rekordbox and Traktor beatgrids on tracks both have analysed.

For each overlapping track with a constant-tempo rekordbox grid and matching BPM, compute
  delta = (traktor_anchor_ms - rekordbox_first_beat_ms) wrapped into (-beat/2, +beat/2]
and group by file type / MP3 encoder tag. A consistent non-zero delta for a group (e.g. ~26 ms
for some MP3s) is the offset a converter must apply to cues and grids. Read-only.
"""
import statistics
import warnings
from collections import Counter, defaultdict
from pathlib import Path

from lxml import etree
from mutagen.mp3 import MP3
from pyrekordbox import MasterDatabase

from mp3offset import classify
from probe import NML, nml_path, norm

warnings.filterwarnings("ignore")


def mp3_encoder(path: str) -> str:
    try:
        enc = (MP3(path).info.encoder_info or "").split(" ")[0]
        return f"mp3:{enc or 'no-encoder-tag'}"
    except Exception:  # noqa: BLE001
        return "mp3:unreadable"


def main():
    tree = etree.parse(str(NML))
    t_grid = {}
    for e in tree.iter("ENTRY"):
        loc = e.find("LOCATION")
        if loc is None:
            continue
        for c in e.findall("CUE_V2"):
            if c.get("TYPE") == "4":
                bpm_el = e.find("TEMPO")
                t_grid[nml_path(loc)] = (float(c.get("START")), float(bpm_el.get("BPM")) if bpm_el is not None else None)
                break

    db = MasterDatabase()
    groups = defaultdict(list)
    for c in db.get_content():
        p = norm(c.FolderPath or "")
        if p not in t_grid or not Path(p).exists():
            continue
        try:
            bg = next((f.get("beat_grid") for f in db.read_anlz_files(c).values() if f.get("beat_grid") is not None), None)
        except Exception:  # noqa: BLE001
            continue
        if bg is None:
            continue
        _, bpms, times = bg
        if len(bpms) == 0 or max(bpms) - min(bpms) > 0.05:
            continue
        t_anchor, t_bpm = t_grid[p]
        rb_bpm = float(bpms[0])
        if not t_bpm or abs(t_bpm - rb_bpm) > 0.05:  # different tempo detection -> not comparable
            groups["(bpm mismatch)"].append(None)
            continue
        beat = 60000.0 / rb_bpm
        d = (t_anchor - times[0] * 1000.0) % beat
        if d > beat / 2:
            d -= beat
        ext = Path(p).suffix.lower()
        key = ("mp3:case-" + "".join(classify(p)[0])) if ext == ".mp3" else ext
        groups[key].append(d)

    print(f"{'group':28} {'n':>5} {'median ms':>10} {'within ±3ms of median':>22}")
    for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        vals = [x for x in v if x is not None]
        if not vals:
            print(f"{k:28} {len(v):>5}")
            continue
        med = statistics.median(vals)
        tight = sum(abs(x - med) <= 3 for x in vals)
        print(f"{k:28} {len(vals):>5} {med:>10.2f} {tight:>16}/{len(vals)}")
        hist = Counter(int((x // 10) * 10) for x in vals)
        print("    10ms histogram:", " ".join(f"{b:+d}:{n}" for b, n in sorted(hist.items()) if n >= 5))


if __name__ == "__main__":
    main()
