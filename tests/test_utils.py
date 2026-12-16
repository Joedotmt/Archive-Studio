from __future__ import annotations

from pathlib import PureWindowsPath
from uuid import uuid4

from jvvv import utils
from jvvv.drive_marker import MARKER_IDENTITY, write_drive_marker


def test_format_size_uses_decimal_units_for_drive_labels():
    assert utils.format_size(999) == "999 B"
    assert utils.format_size(1_000) == "1.0 KB"
    assert utils.format_size(1_000_000_000_000) == "1.0 TB"


def test_connected_volume_resolver_matches_identity_not_saved_path(tmp_path):
    mounted = tmp_path / "current-drive"
    mounted.mkdir()
    (mounted / "Archive").mkdir()
    resolver = utils.ConnectedVolumeResolver(
        [
            utils.VolumeSnapshot(
                source_path=str(mounted),
                mount_root=str(mounted),
                source_relative_path="",
                identity_kind="test",
                identity_token="drive-b",
            )
        ]
    )

    old_drive_a = {
        "source_path": str(tmp_path / "old-letter"),
        "identity_kind": "test",
        "identity_token": "drive-a",
        "source_relative_path": "Archive",
    }
    current_drive_b = {
        "source_path": str(tmp_path / "old-letter"),
        "identity_kind": "test",
        "identity_token": "drive-b",
        "source_relative_path": "Archive",
    }

    assert resolver.resolve(old_drive_a) is None
    assert resolver.resolve(current_drive_b) == str(mounted / "Archive")


def test_swapping_marked_archive_drives_at_one_letter(monkeypatch, tmp_path):
    mount = tmp_path / "shared-letter"
    records = {}
    for label in ("AID-001", "AID-151"):
        drive = tmp_path / label
        drive.mkdir()
        token = str(uuid4())
        write_drive_marker(drive, token)
        records[label] = {
            "source_path": str(mount), "source_relative_path": "",
            "identity_kind": MARKER_IDENTITY, "identity_token": token,
        }

    snapshot = utils.VolumeSnapshot(str(mount), str(mount), "", "test", "mounted")
    monkeypatch.setattr(utils, "capture_volume_snapshot", {str(mount): snapshot}.get)
    for connected, offline in (("AID-151", "AID-001"), ("AID-001", "AID-151")):
        drive = tmp_path / connected
        drive.rename(mount)
        resolver = utils.ConnectedVolumeResolver([snapshot])
        assert resolver.resolve_details(records[offline]) == (None, "Waiting for Drive")
        assert resolver.resolve_details(records[connected]) == (str(mount), "")
        mount.rename(drive)


def test_connection_probe_checks_a_shared_saved_path_once(monkeypatch, tmp_path):
    checked = []

    def capture(path):
        checked.append(path)
        return None

    monkeypatch.setattr(utils, "capture_volume_snapshot", capture)
    resolver = utils.ConnectedVolumeResolver([])
    path = str(tmp_path / "Last used drive letter")
    for token in ("disconnected-drive-a", "disconnected-drive-b"):
        assert resolver.resolve({
            "source_path": path, "identity_kind": "test-device", "identity_token": token,
        }) is None
    assert checked == [path]


def test_rename_volume_label_uses_the_volume_containing_the_source(monkeypatch):
    calls = []

    class FakeKernel32:
        def SetVolumeLabelW(self, mount_root, label):
            calls.append((mount_root, label))
            return 1

    monkeypatch.setattr(utils.platform, "system", lambda: "Windows")
    monkeypatch.setattr(utils, "_windows_volume_path_name", lambda path: "E:\\")
    monkeypatch.setattr(
        utils.ctypes,
        "WinDLL",
        lambda name, use_last_error: FakeKernel32(),
    )

    utils.rename_volume_label("E:\\Archive", "AID-042")

    assert calls == [("E:\\", "AID-042")]


def test_windows_ltfs_volume_uses_cartridge_uuid_without_disk_mount_path(monkeypatch):
    root = "Z:\\"
    folder_path = PureWindowsPath(root) / "DestinationFolder"
    reported_folder_mount = str(folder_path) + "\\"
    cartridge_id = "12345678-1234-4234-8234-123456789abc"
    monkeypatch.setattr(utils, "_windows_volume_path_name", {str(folder_path): reported_folder_mount}.get)
    monkeypatch.setattr(utils, "_windows_volume_information", {
        root: ("Tape", "", "LTFS"), reported_folder_mount: ("", "", ""),
    }.__getitem__)
    monkeypatch.setattr(utils, "windows_ltfs_cartridge_uuid", {"Z:": cartridge_id}.get)

    snapshot = utils._capture_windows_volume_snapshot(PureWindowsPath(root))
    assert snapshot.mount_root == root
    assert snapshot.source_relative_path == ""
    assert snapshot.identity_kind == utils.LTFS_IDENTITY
    assert snapshot.identity_token == cartridge_id
    folder = utils._capture_windows_volume_snapshot(folder_path)
    assert folder.mount_root == root
    assert folder.source_path == str(folder_path)
    assert folder.source_relative_path == "DestinationFolder"
    assert folder.identity_token == cartridge_id
