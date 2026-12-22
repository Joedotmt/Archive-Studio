"""Linux-specific launcher checks with local paths and no network."""

import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != "linux":
    pytest.skip("Linux AppImage launcher", allow_module_level=True)

import jvvv_appimage as launcher
from jvvv import app, updates


@pytest.fixture
def image(tmp_path, monkeypatch):
    image = tmp_path / "Archive Studio.AppImage"
    image.touch()
    binaries = tmp_path / "mount" / "usr" / "bin"
    binaries.mkdir(parents=True)
    for name in ("UpdateNix", "sq.version", "ArchiveStudio"):
        (binaries / name).touch()
    monkeypatch.setenv("APPIMAGE", str(image))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("PYINSTALLER_RESET_ENVIRONMENT", "0")
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(
        platform="linux", frozen=True, executable=str(binaries / "ArchiveStudio"),
        _MEIPASS=str(binaries / "_internal"), argv=["ArchiveStudio"],
    ))
    sdk = Mock()
    monkeypatch.setitem(sys.modules, "velopack", sdk)
    manager = sdk.UpdateManager.return_value
    manager.get_is_portable.return_value = True
    manager.get_app_id.return_value = updates.PACKAGE_ID
    manager.get_current_version.return_value = "1.2.3"
    return sdk


def test_linux_uses_per_user_cache_and_same_stable_releases_as_windows(image, tmp_path, monkeypatch):
    controller = Mock()
    monkeypatch.setattr(updates, "UpdateController", controller)
    window = object()
    assert launcher._installed_updater(window) is controller.return_value
    binaries = Path(launcher.sys.executable).parent
    cache = tmp_path / "cache" / updates.PACKAGE_ID
    controller.assert_called_once_with(window, image.UpdateManager.return_value, cache)
    image.VelopackLocatorConfig.assert_called_once_with(
        Path(os.environ["APPIMAGE"]), binaries / "UpdateNix", cache / "packages",
        binaries / "sq.version", binaries, True,
    )
    image.GithubSource.assert_called_once_with(updates.REPOSITORY, prerelease=False)
    image.UpdateManager.assert_called_once_with(
        image.GithubSource.return_value, locator=image.VelopackLocatorConfig.return_value,
    )
    assert (cache / "packages").is_dir()
    updates._manager()
    image.GithubSource.assert_called_with(updates.REPOSITORY, prerelease=False)
    image.UpdateManager.assert_called_with(image.GithubSource.return_value)


@pytest.mark.parametrize("problem", ["no-image", "readonly", "wrong-id", "no-updater"])
def test_missing_or_unusable_update_support_does_not_prevent_launch(image, monkeypatch, problem):
    if problem == "no-image":
        monkeypatch.delenv("APPIMAGE")
    elif problem == "readonly":
        monkeypatch.setattr(launcher.os, "access", lambda *args: False)
    elif problem == "wrong-id":
        image.UpdateManager.return_value.get_app_id.return_value = "Other.App"
    else:
        Path(launcher.sys.executable).with_name("UpdateNix").unlink()
    assert launcher._installed_updater(None) is None
    image.UpdateManager.return_value.check_for_updates.assert_not_called()


def test_main_starts_velopack_without_applying_and_uses_bundled_tools(image, monkeypatch):
    run_app = Mock(return_value=0)
    monkeypatch.setattr(app, "main", run_app)
    assert launcher.main() == 0
    sdk = image.App.return_value
    sdk.set_auto_apply_on_startup.assert_called_once_with(False)
    sdk.set_auto_apply_on_startup.return_value.run.assert_called_once_with()
    run_app.assert_called_once_with(appimage_updater=launcher._installed_updater)
    assert os.environ["PATH"].split(os.pathsep)[0] == str(Path(launcher.sys._MEIPASS) / "tools" / "bin")
    assert os.environ["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_update_worker_never_opens_catalogue_or_calls_startup_hooks(image, monkeypatch):
    monkeypatch.setattr(app, "main", lambda **kwargs: pytest.fail("worker launched the UI"))
    monkeypatch.setattr(updates, "_manager", lambda: pytest.fail("worker used the Windows manager"))
    launcher.sys.argv.append("--download-update")
    manager = image.UpdateManager.return_value
    asset = SimpleNamespace(Version="1.2.4", PackageId=updates.PACKAGE_ID, SHA256="a" * 64)
    update = SimpleNamespace(TargetFullRelease=asset, IsDowngrade=False)
    manager.check_for_updates.return_value = update
    manager.get_update_pending_restart.return_value = asset
    assert launcher.main() == updates.UPDATE_READY
    image.App.assert_not_called()
    manager.download_updates.assert_called_once_with(update)
    manager.wait_exit_then_apply_updates.assert_not_called()
