"""Entry point for the Linux AppImage. Windows continues to use jvvv_app.py."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile


def _cache() -> Path:
    # Main window and download worker must agree even without a QApplication.
    from jvvv.updates import PACKAGE_ID

    base = Path(os.environ.get("XDG_CACHE_HOME", ""))
    return (base if base.is_absolute() else Path.home() / ".cache") / PACKAGE_ID


def _manager():
    import velopack
    from jvvv.updates import PACKAGE_ID, REPOSITORY

    image = Path(os.environ.get("APPIMAGE", ""))
    binaries = Path(sys.executable).parent
    if not image.is_file() or not (binaries / "UpdateNix").is_file():
        raise RuntimeError("Not running from a Velopack AppImage.")
    if not os.access(image.parent, os.W_OK | os.X_OK):
        raise PermissionError("Move the AppImage to a writable folder to enable updates.")
    # Keep packages and instance locks private to this user, outside the mount.
    packages = _cache() / "packages"
    packages.mkdir(mode=0o700, parents=True, exist_ok=True)
    locator = velopack.VelopackLocatorConfig(
        image, binaries / "UpdateNix", packages, binaries / "sq.version", binaries, True,
    )
    # Velopack selects releases.linux.json from the same stable release as Windows.
    source = velopack.GithubSource(REPOSITORY, prerelease=False)
    manager = velopack.UpdateManager(source, locator=locator)
    if manager.get_app_id() != PACKAGE_ID:
        raise RuntimeError("Unexpected AppImage package ID.")
    return manager


def _installed_updater(window):
    from PySide6.QtWidgets import QApplication
    from jvvv.updates import PACKAGE_ID, UpdateController

    QApplication.setDesktopFileName(PACKAGE_ID)
    try:
        manager = _manager()
        QApplication.setApplicationVersion(manager.get_current_version())
    except Exception:
        # Unwritable or damaged installations must still open catalogues.
        return None
    return UpdateController(window, manager, _cache())


def _self_test(tools: Path) -> int:
    """Verify the mounted package offline and without touching user settings."""
    with tempfile.TemporaryDirectory() as temp:
        os.environ.update(HOME=temp, XDG_CACHE_HOME=temp, XDG_CONFIG_HOME=temp,
                          XDG_DATA_HOME=temp, QT_QPA_PLATFORM="offscreen")
        from PySide6.QtWidgets import QApplication
        from jvvv.app import MainWindow
        from jvvv.media_metadata import find_ffprobe
        from jvvv.video_preview import find_ffmpeg

        app = QApplication([])
        window = MainWindow()
        window.updates = _installed_updater(window)
        if window.updates is None:
            raise RuntimeError("Velopack did not recognise the mounted AppImage.")
        window.updates.startup.stop()
        window.show()
        app.processEvents()
        window.close()

        if find_ffmpeg() != str(tools / "ffmpeg") or find_ffprobe() != str(tools / "ffprobe"):
            raise RuntimeError("Bundled FFmpeg or FFprobe not found.")
        clip = Path(temp) / "test.mp4"
        subprocess.run([find_ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "color=size=64x64",
                        "-frames:v", "1", "-c:v", "libx264", clip], timeout=30, check=True)
        result = subprocess.run([find_ffprobe(), "-v", "error", "-show_entries", "stream=codec_name", clip],
                                timeout=30, check=True, capture_output=True)
        if b"h264" not in result.stdout:
            raise RuntimeError("Could not verify the encoded clip.")
        print(f"Verified Archive Studio {app.applicationVersion()} AppImage.")
    return 0


def main() -> int:
    if sys.platform != "linux" or not getattr(sys, "frozen", False):
        raise RuntimeError("For source builds use python -m jvvv.")
    tools = Path(sys._MEIPASS) / "tools" / "bin"
    # Explicit executable settings still take precedence over PATH.
    os.environ["PATH"] = os.pathsep.join([str(tools), os.environ.get("PATH", os.defpath)])
    command = sys.argv[1:2]
    if command == ["--self-test"]:
        return _self_test(tools)
    if command == ["--sample-video"]:
        from jvvv.sampled_preview import main as sample_video

        return sample_video(sys.argv[2:])
    if command == ["--download-update"]:
        from jvvv.updates import download_update

        return download_update(manager_factory=_manager)
    if command != ["--catalogue-location-probe"]:
        import velopack

        velopack.App().set_auto_apply_on_startup(False).run()
        # A restart must use the new AppImage's PyInstaller environment.
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"

    from jvvv.app import main as run_app

    return run_app(appimage_updater=_installed_updater)


if __name__ == "__main__":
    from multiprocessing import freeze_support

    freeze_support()
    raise SystemExit(main())
