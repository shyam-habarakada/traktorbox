"""trakordbox CLI.

  trakordbox sync            # rekordbox -> Traktor, with backup + verification
  trakordbox sync --dry-run  # show what would change; writes nothing
  trakordbox backups         # list backups
  trakordbox restore [FILE]  # put a backup back (latest by default)
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import nml
from .rekordbox import RekordboxReader

NI_DIR = Path.home() / "Documents" / "Native Instruments"
BACKUP_SUBDIR = "Backup/trakordbox"
KEEP_BACKUPS = 30


class SyncError(Exception):
    pass


def find_collection(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_dir():
            p = p / "collection.nml"
        if not p.is_file():
            raise SyncError(f"No collection.nml at {p}")
        return p
    found = sorted(NI_DIR.glob("Traktor */collection.nml"), key=lambda p: p.stat().st_mtime)
    if not found:
        raise SyncError(f"No Traktor collection found under {NI_DIR}. Pass --collection.")
    return found[-1]  # most recently written = the Traktor version in use


def traktor_running() -> bool:
    r = subprocess.run(["pgrep", "-f", r"Traktor Pro [0-9]+\.app/Contents/MacOS/Traktor Pro"],
                       capture_output=True)
    return r.returncode == 0


def backup_dir(collection: Path) -> Path:
    return collection.parent / BACKUP_SUBDIR


def make_backup(collection: Path) -> Path:
    d = backup_dir(collection)
    d.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    dest = d / f"collection_{stamp}.nml"
    n = 1
    while dest.exists():  # never overwrite an existing backup (two runs in the same second)
        dest = d / f"collection_{stamp}_{n}.nml"
        n += 1
    shutil.copy2(collection, dest)
    for old in sorted(d.glob("collection_*.nml"))[:-KEEP_BACKUPS]:
        old.unlink()
    return dest


def atomic_write(target: Path, data: bytes) -> None:
    tmp = target.with_name(f".{target.name}.trakordbox-tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)


def cmd_sync(args) -> int:
    collection = find_collection(args.collection)
    print(f"Traktor collection: {collection}")
    if not args.dry_run and traktor_running():
        raise SyncError("Traktor is running. Quit it first: it rewrites collection.nml on exit "
                        "and would discard the sync.")

    original_bytes = collection.read_bytes()
    mtime_before = collection.stat().st_mtime

    t0 = time.monotonic()
    print("Reading rekordbox library…")
    reader = RekordboxReader()
    lib = reader.load()
    print(f"  {len(lib.tracks)} local tracks, {lib.skipped} skipped (streaming/missing)")

    before = nml.load(collection)
    work = nml.load(collection)
    result = nml.merge(work, lib, grid_for=reader.grid)
    out = nml.serialize(result.tree)
    checks = nml.verify(before, out)

    for k, v in sorted(result.stats.items()):
        print(f"  {v:6}  {k}")
    print(f"Verified: {checks['entries unchanged']} entries untouched, "
          f"{checks['entries with cues added']} with cues added, {checks['entries added']} added; "
          f"Traktor's own playlists unchanged.  ({time.monotonic() - t0:.1f}s)")

    if out == original_bytes:
        print("Already in sync. Nothing to write.")
        return 0
    if args.dry_run:
        dest = Path(args.dry_run_out) if args.dry_run_out else None
        if dest:
            dest.write_bytes(out)
            print(f"Dry run: wrote preview to {dest}")
        else:
            print("Dry run: nothing written.")
        return 0

    # Re-check right before writing: Traktor could have been started, or the file changed.
    if traktor_running():
        raise SyncError("Traktor was started during the sync. Nothing written.")
    if collection.stat().st_mtime != mtime_before:
        raise SyncError("collection.nml changed while syncing. Nothing written; run again.")

    bak = make_backup(collection)
    atomic_write(collection, out)
    if collection.read_bytes() != out:
        shutil.copy2(bak, collection)
        raise SyncError(f"Write check failed; restored backup {bak}")
    print(f"Backup: {bak}")
    print(f"Wrote {collection}. Start Traktor; playlists are under Playlists → {nml.ROOT_FOLDER}.")
    return 0


def cmd_backups(args) -> int:
    d = backup_dir(find_collection(args.collection))
    files = sorted(d.glob("collection_*.nml"))
    if not files:
        print(f"No backups in {d}")
    for f in files:
        print(f"{f}  ({f.stat().st_size / 1e6:.1f} MB)")
    return 0


def cmd_restore(args) -> int:
    collection = find_collection(args.collection)
    if traktor_running():
        raise SyncError("Traktor is running. Quit it before restoring.")
    if args.file:
        src = Path(args.file).expanduser()
    else:
        files = sorted(backup_dir(collection).glob("collection_*.nml"))
        if not files:
            raise SyncError("No backups to restore.")
        src = files[-1]
    data = src.read_bytes()  # read first: the safety backup below must not be able to clobber it
    safety = make_backup(collection)  # so a restore is itself undoable
    atomic_write(collection, data)
    print(f"Restored {src} → {collection}\n(previous state saved as {safety})")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="trakordbox", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--collection", help="path to collection.nml or its Traktor folder (default: auto)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="rekordbox → Traktor")
    s.add_argument("--dry-run", action="store_true", help="report changes, don't touch Traktor")
    s.add_argument("--dry-run-out", metavar="FILE", help="with --dry-run, write the would-be NML here")
    s.set_defaults(func=cmd_sync)
    sub.add_parser("backups", help="list backups").set_defaults(func=cmd_backups)
    r = sub.add_parser("restore", help="restore a backup (latest by default)")
    r.add_argument("file", nargs="?")
    r.set_defaults(func=cmd_restore)
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except (SyncError, nml.VerificationError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
