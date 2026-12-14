"""Semantic diff of output/collection.nml vs the original snapshot: which ENTRYs changed and how."""
from collections import Counter
from lxml import etree
from probe import nml_path

a = etree.parse("output/collection.original.nml").getroot()
b = etree.parse("output/collection.nml").getroot()
ea = {nml_path(e.find("LOCATION")): e for e in a.find("COLLECTION")}
eb = {nml_path(e.find("LOCATION")): e for e in b.find("COLLECTION")}
c = Counter()
for p, e in ea.items():
    o = eb.get(p)
    if o is None:
        c["MISSING in output (bad!)"] += 1
        continue
    if etree.tostring(e, method="c14n") == etree.tostring(o, method="c14n"):
        c["unchanged"] += 1
        continue
    strip = etree.fromstring(etree.tostring(o))
    orig_cues = len(e.findall("CUE_V2"))
    for q in strip.findall("CUE_V2")[orig_cues:]:
        strip.remove(q)
    c["only CUE_V2 appended" if etree.tostring(strip, method="c14n") == etree.tostring(e, method="c14n") else "OTHER CHANGE (bad!)"] += 1
c["new entries"] = len(set(eb) - set(ea))
for k, v in c.items():
    print(f"{v:6}  {k}")
other = [n.get("NAME") for n in b.find("PLAYLISTS/NODE/SUBNODES")]
orig = [n.get("NAME") for n in a.find("PLAYLISTS/NODE/SUBNODES")]
pa = [etree.tostring(n, method="c14n") for n in a.find("PLAYLISTS/NODE/SUBNODES")]
pb = [etree.tostring(n, method="c14n") for n in b.find("PLAYLISTS/NODE/SUBNODES")][: len(pa)]
print("existing Traktor playlist nodes identical:", pa == pb, "| top-level now:", other)
