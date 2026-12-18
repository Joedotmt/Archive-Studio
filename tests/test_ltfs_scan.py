import struct
from types import SimpleNamespace

import pytest

from jvvv import scanner
from jvvv.database import Database
from jvvv.drive_marker import MARKER_NAME
from jvvv.media_metadata import MediaMetadata
from jvvv.utils import VolumeSnapshot
from jvvv.windows_ltfs import LTFS_IDENTITY, _parse_position


def _attribute(name, value, last=False):
    size = (9 + len(name) + len(value) + 3) & ~3
    header = struct.pack("<IBBH", 0 if last else size, 0, len(name), len(value))
    return (header + name + b"\0" + value).ljust(size, b"\0")


def test_ltfs_position_decodes_windows_eas_and_rejects_bad_records():
    data = _attribute(b"ltfs.partition", b"b") + _attribute(b"ltfs.startblock", b"832480", True)
    assert _parse_position(data) == ("b", 832480)
    assert _parse_position(_attribute(b"LTFS.STARTBLOCK", b"00010\0") +
                           _attribute(b"LTFS.PARTITION", b"A", True)) == ("a", 10)
    for bad in (b"", data[:24], data[:-4], data.replace(b"832480", b"123.45"),
                data.replace(b"b", b"7"), b"\x04" + data[1:],
                _attribute(b"ltfs.startblock", b"100", True)):
        assert _parse_position(bad) is None


@pytest.fixture
def tape(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    snapshot = VolumeSnapshot(str(source), str(source), "", LTFS_IDENTITY, "cartridge")
    monkeypatch.setattr(scanner, "capture_volume_snapshot", lambda _: snapshot)
    monkeypatch.setattr(scanner, "resolve_volume_source_path", lambda _: str(source))
    monkeypatch.setattr("jvvv.scan_preview.physical_disk_key", lambda _: (7, 0))
    db = Database(tmp_path / "test.jvvv")
    try:
        yield source, db, db.create_volume("Tape", str(source))
    finally:
        db.close()


@pytest.mark.parametrize("mode", ["tape", "no_positions", "disk"])
def test_hash_order_across_folders(tape, monkeypatch, mode):
    source, db, volume = tape
    positions = {
        "root.bin": ("b", 100),
        "A/late.bin": ("b", 10),
        "A/missing.bin": None,
        "B/early.bin": ("b", 2),
        "B/empty.bin": None,
        "B/first.bin": ("a", 900),
        "B/tied.bin": ("b", 10),
    }
    for name in positions:
        path = source / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"" if name.endswith("empty.bin") else b"file")
    (source / MARKER_NAME).write_bytes(b"ignored")
    queries, reads, progress = [], [], []

    def position(path):
        relative = path.relative_to(source).as_posix()
        queries.append(relative)
        return positions[relative] if mode == "tape" else None

    if mode == "disk":
        monkeypatch.setattr(scanner, "capture_volume_snapshot", lambda _: None)
    monkeypatch.setattr(scanner, "file_position", position)
    scan = scanner.VolumeScanner(db, progress_callback=lambda *args: progress.append(args[-1]))
    hash_file = scan._hash_file

    def record_read(path, info, relative, *args):
        reads.append(relative)
        return hash_file(path, info, relative, *args)

    monkeypatch.setattr(scan, "_hash_file", record_read)
    result = scan.scan(volume)
    assert result.indexed and result.errors_count == 0
    assert result.files_hashed == result.files_seen == len(positions)
    assert result.bytes_hashed == 24
    assert queries == ([] if mode == "disk" else [p for p in positions if p != "B/empty.bin"])
    if mode == "tape":
        assert reads == ["B/first.bin", "B/early.bin", "A/late.bin", "B/tied.bin",
                         "root.bin", "A/missing.bin", "B/empty.bin"]
        assert any("1 without positions" in message for message in progress)
    else:
        assert reads == list(positions)
        assert any("positions unavailable" in message for message in progress) == (mode == "no_positions")
    folder = db.get_folder_by_path(volume, "A")
    assert {row["name"] for row in db.list_files(volume, folder["id"])} == {"late.bin", "missing.bin"}


def test_cancel_during_tape_planning_rolls_back(tape, monkeypatch):
    source, db, volume = tape
    (source / "existing.bin").write_bytes(b"old")
    monkeypatch.setattr(scanner, "file_position", lambda _: ("a", 1))
    assert scanner.VolumeScanner(db).scan(volume).indexed
    (source / "new").mkdir()
    (source / "new" / "added.bin").write_bytes(b"new")
    queries = []
    monkeypatch.setattr(scanner, "file_position", lambda path: queries.append(path))
    result = scanner.VolumeScanner(db, cancel_callback=lambda: bool(queries)).scan(volume)
    assert result.status == "cancelled" and result.bytes_hashed == 0
    assert db.get_folder_by_path(volume, "new") is None
    assert db.get_volume(volume)["indexed_file_count"] == 1


@pytest.mark.parametrize("staged", [True, False])
def test_tape_media_inspection_without_previews_and_hash_verified_reuse(tape, monkeypatch, staged):
    source, db, volume = tape
    movie = source / "clip.mp4"
    movie.write_bytes(b"first")
    monkeypatch.setattr(scanner, "file_position", lambda _: ("b", 50))
    if not staged:
        monkeypatch.setattr("jvvv.scan_preview.physical_disk_key", lambda _: None)
    inspected = []

    def inspect(path, **kwargs):
        inspected.append((path, path.read_bytes()))
        return MediaMetadata(status="complete", media_kind="video", duration_ms=1000)

    scan = scanner.VolumeScanner(db, media_extractor=SimpleNamespace(inspect=inspect))
    assert scan.scan(volume).files_hashed == 1
    path, data = inspected[0]
    assert data == b"first"
    assert (path != movie) == staged
    if staged:
        assert not path.exists()
    second = scan.scan(volume)
    assert second.media_metadata_reused == 1 and second.bytes_hashed == 5
    assert len(inspected) == 1
    movie.write_bytes(b"second")
    assert scan.scan(volume).media_metadata_reused == 0
    assert inspected[-1][1] == b"second"
