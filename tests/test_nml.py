from datetime import date

import pytest
from lxml import etree

from trakordbox import nml
from trakordbox.model import Cue, Grid, Library, Playlist, Track

M = "/Users/me/Music"

FIXTURE = f"""<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<NML VERSION="20"><HEAD COMPANY="www.native-instruments.com" PROGRAM="Traktor Pro 4"></HEAD>
<COLLECTION ENTRIES="2"><ENTRY TITLE="Known" AUDIO_ID="XYZ"><LOCATION DIR="/:Users/:me/:Music/:" FILE="known.mp3" VOLUME="Macintosh HD" VOLUMEID="Macintosh HD"></LOCATION>
<CUE_V2 NAME="AutoGrid" DISPL_ORDER="0" TYPE="4" START="100.000000" LEN="0.000000" REPEATS="-1" HOTCUE="-1"><GRID BPM="120.000000"></GRID>
</CUE_V2>
</ENTRY>
<ENTRY TITLE="Has cues"><LOCATION DIR="/:Users/:me/:Music/:" FILE="cued.flac" VOLUME="Macintosh HD" VOLUMEID="Macintosh HD"></LOCATION>
<CUE_V2 NAME="mine" DISPL_ORDER="0" TYPE="0" START="5.000000" LEN="0.000000" REPEATS="-1" HOTCUE="0"></CUE_V2>
</ENTRY>
</COLLECTION>
<SETS ENTRIES="0"></SETS>
<PLAYLISTS><NODE TYPE="FOLDER" NAME="$ROOT"><SUBNODES COUNT="1"><NODE TYPE="PLAYLIST" NAME="Mine"><PLAYLIST ENTRIES="1" TYPE="LIST" UUID="abc"><ENTRY><PRIMARYKEY TYPE="TRACK" KEY="Macintosh HD/:Users/:me/:Music/:known.mp3"></PRIMARYKEY>
</ENTRY>
</PLAYLIST>
</NODE>
</SUBNODES>
</NODE>
</PLAYLISTS>
<INDEXING></INDEXING>
</NML>
"""


def tree():
    return etree.ElementTree(etree.fromstring(FIXTURE.encode()))


def library():
    return Library(
        tracks={
            "1": Track(id="1", path=f"{M}/known.mp3", title="Known",
                       cues=[Cue(1, 1000.0), Cue(5, 2000.0), Cue(0, 3000.0), Cue(2, 4000.0, end_ms=6000.0)]),
            "2": Track(id="2", path=f"{M}/cued.flac", cues=[Cue(1, 9.0)]),
            "3": Track(id="3", path="/Volumes/USB/new & <odd>.wav", title="New", artist="A", key="5A",
                       bpm=124.0, rating=3, cues=[Cue(9, 500.0)]),
        },
        playlists=[
            Playlist("Set", track_ids=["3", "1", "404"]),
            Playlist("Folder", is_folder=True, children=[Playlist("Inner", track_ids=["2"])]),
        ],
    )


def entry(t, path):
    return next(e for e in t.getroot().find("COLLECTION") if nml.entry_path(e) == path)


def run(t=None, lib=None):
    t = t or tree()
    res = nml.merge(t, lib or library(), grid_for=lambda tr: Grid(250.0, 124.0) if tr.id == "3" else None,
                    today=date(2026, 12, 14))
    return res, nml.serialize(res.tree)


@pytest.mark.parametrize("name,value", [("5A", 12), ("8B", 0), ("8A", 21), ("12B", 4), ("Dm", 14),
                                        ("F#", 6), ("C#m", 13), ("", None), ("??", None)])
def test_key(name, value):
    assert nml.traktor_key(name) == value


def test_location_roundtrip():
    for p in [f"{M}/a b/c.mp3", "/Volumes/USB/x/y.wav"]:
        v, d, f = nml.split_location(p)
        el = etree.Element("ENTRY")
        etree.SubElement(el, "LOCATION", DIR=d, FILE=f, VOLUME=v)
        assert nml.entry_path(el) == p
    assert nml.primary_key(f"{M}/x.mp3") == "Macintosh HD/:Users/:me/:Music/:x.mp3"


def test_cues_added_with_offset_and_slots():
    res, _ = run()
    cues = [(q.get("TYPE"), float(q.get("START")), float(q.get("LEN")), q.get("HOTCUE"))
            for q in entry(res.tree, f"{M}/known.mp3").findall("CUE_V2")[1:]]
    assert cues == [
        ("0", 3028.0, 0.0, "-1"),  # memory cue
        ("0", 1028.0, 0.0, "0"),  # A
        ("5", 4028.0, 2000.0, "1"),  # B loop
        ("0", 2028.0, 0.0, "3"),  # D (Kind 5)
    ]
    assert entry(res.tree, f"{M}/known.mp3").get("AUDIO_ID") == "XYZ"


def test_existing_traktor_cues_left_alone():
    res, _ = run()
    assert len(entry(res.tree, f"{M}/cued.flac").findall("CUE_V2")) == 1
    assert res.stats["tracks with cues already in Traktor (left alone)"] == 1


def test_new_entry():
    res, _ = run()
    e = entry(res.tree, "/Volumes/USB/new & <odd>.wav")
    assert e.find("LOCATION").get("VOLUME") == "USB"
    assert e.find("MUSICAL_KEY").get("VALUE") == "12"
    assert e.find("INFO").get("RANKING") == "153"
    hot = [q for q in e.findall("CUE_V2") if q.get("TYPE") == "0"]
    assert hot[0].get("HOTCUE") == "7" and float(hot[0].get("START")) == 500.0  # H, no offset on wav
    grid = [q for q in e.findall("CUE_V2") if q.get("TYPE") == "4"][0]
    assert float(grid.get("START")) == 250.0 and grid.find("GRID").get("BPM") == "124.000000"
    assert res.tree.getroot().find("COLLECTION").get("ENTRIES") == "3"


def test_playlists_mirrored():
    res, out = run()
    root = etree.fromstring(out)
    nodes = root.find("PLAYLISTS/NODE/SUBNODES").findall("NODE")
    assert [n.get("NAME") for n in nodes] == ["Mine", "rekordbox"]
    rb = nodes[1]
    s = rb.find("SUBNODES/NODE[@NAME='Set']/PLAYLIST")
    assert s.get("ENTRIES") == "2"
    assert [k.get("KEY") for k in s.iter("PRIMARYKEY")] == [
        "USB/:new & <odd>.wav", "Macintosh HD/:Users/:me/:Music/:known.mp3"]
    assert rb.find("SUBNODES/NODE[@NAME='Folder']/SUBNODES/NODE[@NAME='Inner']/PLAYLIST").get("ENTRIES") == "1"
    assert res.stats["playlist entries skipped (file not on disk)"] == 1


def test_serialize_matches_traktor_style():
    _, out = run()
    assert out.startswith(b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n<NML')
    assert b"/>" not in out


def test_verify_passes_and_is_idempotent():
    before = tree()
    _, out1 = run()
    checks = nml.verify(before, out1)
    assert checks["entries with cues added"] == 1 and checks["entries added"] == 1
    # Second sync on the output changes nothing.
    t2 = etree.ElementTree(etree.fromstring(out1))
    _, out2 = run(t2)
    assert out2 == out1


@pytest.mark.parametrize("tamper", [
    lambda r: r.find("COLLECTION").remove(r.find("COLLECTION")[0]),
    lambda r: r.find("COLLECTION")[0].set("TITLE", "changed"),
    lambda r: r.find("PLAYLISTS/NODE/SUBNODES/NODE").set("NAME", "renamed"),
    lambda r: r.find("COLLECTION")[0].find("CUE_V2").set("START", "1"),
])
def test_verify_rejects_unwanted_changes(tamper):
    before = tree()
    _, out = run()
    r = etree.fromstring(out)
    tamper(r)
    with pytest.raises(nml.VerificationError):
        nml.verify(before, etree.tostring(r))


def test_colon_in_filename_encoded_like_traktor():
    v, d, f = nml.split_location(f"{M}/Bremer:McCoy - Harmoni.mp3")
    assert (d, f) == ("/:Users/:me/:Music/:", "Bremer//McCoy - Harmoni.mp3")  # as Traktor 4.5.1 writes it
    el = etree.Element("ENTRY")
    etree.SubElement(el, "LOCATION", DIR=d, FILE=f, VOLUME=v)
    assert nml.entry_path(el) == f"{M}/Bremer:McCoy - Harmoni.mp3"
    # A colon in a folder name round-trips too.
    v, d, f = nml.split_location("/a:b/c.mp3")
    assert d == "/:a//b/:"
    el2 = etree.Element("ENTRY")
    etree.SubElement(el2, "LOCATION", DIR=d, FILE=f, VOLUME=v)
    assert nml.entry_path(el2) == "/a:b/c.mp3"


def test_case_insensitive_match_uses_traktor_key():
    lib = Library(tracks={"1": Track(id="1", path=f"{M}/KNOWN.mp3")},
                  playlists=[Playlist("P", track_ids=["1"])])
    res = nml.merge(tree(), lib, today=date(2026, 12, 14))
    assert res.stats["tracks added"] == 0
    pk = [k.get("KEY") for k in res.tree.getroot().iter("PRIMARYKEY")][-1]
    assert pk == "Macintosh HD/:Users/:me/:Music/:known.mp3"
