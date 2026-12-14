# traktorbox

> [!WARNING]
> **Work in progress.** This tool writes to your Traktor `collection.nml`. It verifies its output and makes a
> backup before every write, but it has only been tested on one library (macOS, rekordbox 7, Traktor Pro 4.5.1).
> Keep your own backups. See the [TODO list](#todo) for what's missing.

Sync rekordbox 7 playlists and cues into Traktor Pro 4 (`collection.nml`). Music files stay where they are;
tracks are matched by absolute path. Currently one-way: rekordbox → Traktor.

Requires macOS, [uv](https://docs.astral.sh/uv/), rekordbox 7 and Traktor Pro 4.

## Usage

```bash
uv sync
uv run traktorbox sync --dry-run   # what would change; touches nothing
uv run traktorbox sync             # quit Traktor first
uv run traktorbox backups          # list backups
uv run traktorbox restore          # put the latest backup back (itself backed up first)
```

The collection is found automatically: the most recently written
`~/Documents/Native Instruments/Traktor */collection.nml`. Use `--collection PATH` to override it.

## What `sync` does

1. Refuses to run if Traktor is open. Traktor rewrites `collection.nml` on exit, which would discard the sync.
2. Reads rekordbox's `master.db` and analysis files with [pyrekordbox](https://github.com/dylanljones/pyrekordbox)
   (read-only; rekordbox may stay open).
3. Merges into the Traktor collection:
   - **Tracks only in rekordbox** are added with title, artist, album, genre, label, comment, rating, key, BPM,
     first-beat grid marker and cues. Traktor analyses them as usual.
   - **Tracks in both** keep Traktor's own analysis (grid, key, waveform). rekordbox hotcues, memory cues and
     loops are copied **only if the Traktor track has no cues yet**, so Traktor-side cue edits are never overwritten
     and re-running never duplicates cues.
   - **Playlists** are mirrored under **Playlists → rekordbox**. That folder is rebuilt on every sync; your
     other Traktor playlists are never touched.
4. Verifies the result before writing. It checks that every existing track is unchanged or only has cues added,
   that Traktor's own playlists and settings are identical, and that every playlist entry points at a real track.
   If any check fails, nothing is written.
5. Backs up the current file to `<Traktor folder>/Backup/traktorbox/` (keeps the last 30), then replaces it
   atomically.

## Conversion details

| rekordbox | Traktor |
|---|---|
| Hotcue A–H (`Kind` 1,2,3,5–9) | Hotcue pads 1–8 |
| Memory cue | Cue with no pad |
| Loop | Loop cue (`TYPE=5`) |
| Key (Camelot or classic) | `MUSICAL_KEY` 0–23 |
| Rating 0–5 | `RANKING` ×51 |
| Cue/grid position on MP3s | **+28 ms** (median over 1,055 MP3s on Traktor 4.5.1 vs rekordbox 7, confirmed by ear) |

**Paths.** Tracks are matched case-insensitively, as macOS volumes are by default. rekordbox can remember
`AIR - x.mp3` after the file has been renamed to `Air - x.mp3`. New entries use the spelling actually on disk.
A `:` in a filename (shown as `/` in Finder) is written as `//`, the same way Traktor writes it.

**Re-syncing.** Running `sync` again rebuilds the rekordbox playlists. Cues are only copied to tracks
that have none in Traktor, so cue edits made in rekordbox *after* the first sync aren't picked up yet.

## TODO

Done:

- [x] Read rekordbox 7 library (tracks, playlists, cues, beatgrids) via pyrekordbox
- [x] Match tracks by path (case-insensitive, Traktor's `:` → `//` escaping)
- [x] Mirror rekordbox playlists and folders into Traktor
- [x] Copy hotcues, memory cues and loops, with the +28 ms MP3 offset confirmed by ear
- [x] Add rekordbox-only tracks to the Traktor collection
- [x] Safety: Traktor-running check, output verification, backups, atomic write, `restore`

Next:

- [ ] **Reverse sync (Traktor → rekordbox)**: playlists, cues and new tracks (rekordbox XML import or
      pyrekordbox `commit()`)
- [ ] **Flexible beatgrid support**: map variable-tempo rekordbox grids (~10% of tracks) to Traktor 4
      multi-marker grids. The NML format needs confirming from a Traktor-made flexible grid first
- [ ] Re-sync cues edited in rekordbox after the first sync (today cues are only added to tracks with none)
- [ ] Conflict policy when both sides changed cues/grids
- [ ] Remove stale entries traktorbox created earlier (e.g. tracks deleted from rekordbox)
- [ ] rekordbox smart playlists → Traktor smartlists
- [ ] Cue colours, track colours, memory-cue names
- [ ] Confirm the MP3 offset rule across encoders (all measured files had valid LAME tags)
- [ ] Optionally write rekordbox beatgrids over Traktor's for tracks in both libraries
- [ ] External drives (`/Volumes/...`): only exercised in tests so far
- [ ] Windows paths

## Development

```bash
uv run pytest
```

The original research spike (probes, offset measurements) was removed from the tree; it is in the git history at commit `c41a89d`.
