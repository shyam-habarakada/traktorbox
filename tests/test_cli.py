"""End-to-end sync/backup/restore against a temp collection, with rekordbox and the process check faked."""
from trakordbox import cli
from trakordbox.model import Cue, Library, Playlist, Track

from test_nml import FIXTURE, M


class FakeReader:
    def load(self):
        return Library(tracks={"1": Track(id="1", path=f"{M}/known.mp3", cues=[Cue(1, 1000.0)])},
                       playlists=[Playlist("P", track_ids=["1"])])

    def grid(self, t):
        return None


def setup(tmp_path, monkeypatch, running=False):
    col = tmp_path / "Traktor 9" / "collection.nml"
    col.parent.mkdir()
    col.write_text(FIXTURE)
    monkeypatch.setattr(cli, "RekordboxReader", FakeReader)
    monkeypatch.setattr(cli, "traktor_running", lambda: running)
    return col


def test_refuses_while_traktor_running(tmp_path, monkeypatch, capsys):
    col = setup(tmp_path, monkeypatch, running=True)
    assert cli.main(["--collection", str(col), "sync"]) == 1
    assert "Traktor is running" in capsys.readouterr().err
    assert col.read_text() == FIXTURE


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    col = setup(tmp_path, monkeypatch)
    assert cli.main(["--collection", str(col), "sync", "--dry-run"]) == 0
    assert col.read_text() == FIXTURE
    assert not (col.parent / "Backup").exists()


def test_sync_backup_restore(tmp_path, monkeypatch):
    col = setup(tmp_path, monkeypatch)
    assert cli.main(["--collection", str(col), "sync"]) == 0
    synced = col.read_bytes()
    assert b'NAME="rekordbox"' in synced
    backups = list((col.parent / "Backup" / "trakordbox").glob("collection_*.nml"))
    assert len(backups) == 1 and backups[0].read_text() == FIXTURE
    # second run: nothing to do, no new backup
    assert cli.main(["--collection", str(col), "sync"]) == 0
    assert col.read_bytes() == synced
    assert len(list((col.parent / "Backup" / "trakordbox").glob("*.nml"))) == 1
    # restore puts the original back
    assert cli.main(["--collection", str(col), "restore", str(backups[0])]) == 0
    assert col.read_text() == FIXTURE
