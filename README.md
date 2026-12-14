# trakordbox

Sync rekordbox 7 playlists and cues into Traktor Pro 4 (`collection.nml`). Music files stay where they are;
tracks are matched by absolute path.

## Usage

```bash
uv sync
uv run trakordbox sync --dry-run   # what would change; touches nothing
uv run trakordbox sync             # quit Traktor first
uv run trakordbox backups          # list backups
uv run trakordbox restore          # put the latest backup back (itself backed up first)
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
5. Backs up the current file to `<Traktor folder>/Backup/trakordbox/` (keeps the last 30), then replaces it
   atomically.

## Conversion details

| rekordbox | Traktor |
|---|---|
| Hotcue A–H (`Kind` 1,2,3,5–9) | Hotcue pads 1–8 |
| Memory cue | Cue with no pad |
| Loop | Loop cue (`TYPE=5`) |
| Key (Camelot or classic) | `MUSICAL_KEY` 0–23 |
| Rating 0–5 | `RANKING` ×51 |
| Cue/grid position on MP3s | **+28 ms** (measured and confirmed by ear, see the spike) |

**Paths.** Tracks are matched case-insensitively, as macOS volumes are by default. rekordbox can remember
`AIR - x.mp3` after the file has been renamed to `Air - x.mp3`. New entries use the spelling actually on disk.
A `:` in a filename (shown as `/` in Finder) is written as `//`, the same way Traktor writes it.

**Re-syncing.** Running `sync` again rebuilds the rekordbox playlists. Cues are only copied to tracks
that have none in Traktor, so cue edits made in rekordbox *after* the first sync aren't picked up yet.

Not handled yet: flexible (variable-tempo) beatgrids (these get one anchor and BPM), rekordbox smart playlists,
colours, Traktor → rekordbox.

## Development

```bash
uv run pytest
```

Research and measurements: [spikes/20261214-rekordbox-to-traktor](spikes/20261214-rekordbox-to-traktor/README.md).
