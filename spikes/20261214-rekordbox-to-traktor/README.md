# Spike: rekordbox 7 → Traktor Pro 4 (2026-12-14)

Can we bring rekordbox playlists, cues and grids into Traktor's `collection.nml`
while the music files stay where they are? **Yes.** This spike produces a merged
*copy* of the collection and never writes to either live library.

## Run

```bash
uv sync
uv run python probe.py          # overlap / cue / grid stats (read-only)
uv run python offset_check.py   # measures rekordbox↔Traktor timing offset on shared tracks
uv run python convert.py        # writes output/collection.nml (+ collection.original.nml snapshot)
uv run python verify.py         # semantic diff of output vs snapshot
```

Inputs: rekordbox `master.db` via `pyrekordbox` (it finds the DB and key automatically) and
`~/Documents/Native Instruments/Traktor 4.5.1/collection.nml`.

## What's in the libraries (2026-12-14)

| | count |
|---|---|
| rekordbox tracks | 1,621 (17 are streaming/missing files) |
| Traktor entries | 1,536 |
| Same absolute path in both | **1,497** |
| Only in rekordbox (local) | 107 |
| rekordbox tracks with hotcues | 674 |
| Traktor entries with user cues (not factory/grid) | ~6 |
| rekordbox playlists | 52 lists + 1 folder, no smart lists |

Most tracks already exist in Traktor. The value to move is **playlists and cues**, not tracks.

## Findings

1. **Matching by absolute path works.** All files are on `Macintosh HD` under iCloud Drive.
   NML location = `VOLUME` + `DIR` (with `/:` separators) + `FILE`. Playlist entries reference
   tracks by `PRIMARYKEY KEY="Macintosh HD/:Users/:…/:file.mp3"`. Normalise to NFC before comparing.
2. **Timing offset: ~+28 ms on MP3s, and the published rule doesn't match.** `offset_check.py` compares
   Traktor's AutoGrid anchor with rekordbox's first PQTZ beat on 1,055 shared constant-tempo MP3s.
   Median Traktor − rekordbox = **+28.3 ms**. 70% fall within ±3 ms and 85% within 20–40 ms; it is one cluster.
   **All of them have a valid LAME tag** (case D), and dj-data-converter's `offset.clj` assigns
   case D an offset of 0. That rule was derived on Traktor 2/3 and rekordbox 5, and it does not hold here.
   The converter applies `--mp3-offset-ms 28` to every MP3. ⚠️ This comes from comparing
   grid anchors (analysis noise included), so **confirm by ear**: a hotcue on a kick drum should land
   on the transient in Traktor.
   ✅ **Confirmed by ear on 2026-12-14**, on Ross From Friends – Burner (A–F) and Dennis Cruz & Eddy M – Goldigger
   (A,B,C,E,F). With +28 ms the hotcues land correctly in Traktor 4.5.1.
3. **Grids:** 10% of rekordbox grids are variable-tempo. **Traktor 4 supports flexible beatgrids**
   (multiple grid markers, kept separately from hotcues; see
   [NI forum](https://community.native-instruments.com/discussion/comment/170903)). In NML v20 each grid
   marker appears to be a `CUE_V2 TYPE="4"` with a `<GRID BPM=…>` child, so variable rekordbox grids can map
   to one marker per tempo change. ⚠️ Not yet confirmed: the current collection has exactly one
   TYPE=4 marker per entry, so none have a flexible grid to learn from. **Next:** set a flexible grid on one track in Traktor
   and inspect the NML. The spike currently writes only the first beat and BPM on new entries, and leaves
   existing Traktor grids alone.
4. **Hotcue slots:** rekordbox `djmdCue.Kind` is 0 for memory cues. Hotcues use 1,2,3,5,6,7,8,9 (4 is
   skipped), mapped to Traktor `HOTCUE` 0–7. The data agrees (Kind 9 is used, Kind 4 only once), but
   The same two tracks loaded with their hotcues on the expected Traktor pads and sounded right in a listening test (2026-12-14).
5. **Key:** rekordbox stores Camelot (`5A`) or classic (`Dm`) names. Traktor `MUSICAL_KEY VALUE` is 0–11 for
   major C..B and 12–23 for minor C..B.
6. **NML writing:** edit in place with lxml so that `AUDIO_ID` and unknown attributes survive. Serialise with
   Traktor's exact prolog and no self-closing tags. `traktor-nml-utils` (GPL-3, xsdata models) is good as
   an independent parser and validator, but it drops unknown attributes, so don't round-trip through it.
7. **Traktor must be closed** when `collection.nml` is replaced. Back it up first.

## Converter policy (spike defaults)

- Tracks in both: keep Traktor's analysis (grid, key, AUDIO_ID). Add rekordbox cues **only if** the
  Traktor entry has no user cues (643 entries get cues; 6 are skipped).
- rekordbox-only tracks: new ENTRY with title, artist, album, genre, label, comment, rating (×51),
  key, BPM, grid anchor and cues. Traktor analyses them on load.
- Playlists are mirrored under a top-level `rekordbox` folder that is replaced on every run (idempotent).
  Traktor's own playlists are untouched (verified with `verify.py`).

`verify.py` result: 893 entries unchanged, 643 changed only by appended `CUE_V2`, 107 new, and
existing playlist nodes are identical.

## Not yet tested / open questions

- Loading in Traktor 4.5.1: the output was copied in at 15:42 and Traktor loaded it at 15:43 with no log errors
  (`Logs/Traktor.log`: "Collection load time: 0.27 seconds"). The playlists sit in a `rekordbox` folder at
  the bottom of the Playlists tree. **Confirmed visible in the Traktor UI (2026-12-14).**
- Flexible beatgrid mapping (see finding 3). **Deferred by decision on 2026-12-14**: variable-tempo tracks keep a first-beat anchor plus one BPM for now.
- Whether Traktor re-analyses the new entries and overwrites the seeded grid (set `LOCK`?).
- Cue colours, track colours, memory-cue names, and loop behaviour in Traktor.
- Two-way sync: Traktor edits flowing back to rekordbox (write via XML import or pyrekordbox `commit()`).
- Background reading: dj-data-converter `offset.clj` / `traktor/cue.clj`, and Lexicon's
  grid handling (500-marker cap, one marker per beat for variable grids).
