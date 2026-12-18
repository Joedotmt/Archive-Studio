from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QLockFile, QProcess
from PySide6.QtWidgets import QApplication, QMessageBox

from jvvv import updates
from jvvv.app import MainWindow


@pytest.fixture
def manager(monkeypatch):
    asset = SimpleNamespace(PackageId=updates.PACKAGE_ID, Version="1.2.3", SHA256="a" * 64, NotesMarkdown="")
    manager = Mock()
    manager.get_current_version.return_value = "1.2.2"
    manager.check_for_updates.return_value = SimpleNamespace(TargetFullRelease=asset, IsDowngrade=False)
    manager.get_update_pending_restart.return_value = asset
    monkeypatch.setattr(updates, "_manager", lambda: manager)
    return manager


def test_download_stages_only_expected_stable_upgrade(manager):
    assert updates.download_update() == updates.UPDATE_READY
    manager.download_updates.assert_called_once_with(manager.check_for_updates.return_value)
    manager.wait_exit_then_apply_updates.assert_not_called()
    manager.get_update_pending_restart.return_value = None
    assert updates.download_update() == 1
    manager.check_for_updates.return_value = None
    assert updates.download_update() == 0
    manager.check_for_updates.side_effect = OSError("offline")
    assert updates.download_update() == 1


@pytest.mark.parametrize("reason", ["downgrade", "other_app", "missing_hash"])
def test_reject_invalid_feed_entries(manager, reason):
    update = manager.check_for_updates.return_value
    if reason == "downgrade":
        update.IsDowngrade = True
    elif reason == "other_app":
        update.TargetFullRelease.PackageId = "Other.App"
    else:
        update.TargetFullRelease.SHA256 = ""
    assert updates.download_update() == 1
    manager.download_updates.assert_not_called()


@pytest.fixture
def controller(monkeypatch, tmp_path, manager):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.updates = updates.UpdateController(window, manager, tmp_path)
    window.updates.startup.stop()
    try:
        yield window.updates
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_check_is_nonblocking_and_automatic_failures_are_quiet(controller, monkeypatch):
    start = Mock()
    notify = Mock()
    monkeypatch.setattr(controller.worker, "start", start)
    monkeypatch.setattr(QMessageBox, "information", notify)
    controller.check()
    assert not controller.action.isEnabled()
    start.assert_called_once_with(updates.sys.executable, ["--download-update"])
    controller._finished(1, QProcess.ExitStatus.NormalExit)
    notify.assert_not_called()
    assert controller.action.isEnabled()
    controller.action.trigger()
    controller._finished(0, QProcess.ExitStatus.NormalExit)
    assert "1.2.2 is up to date" in notify.call_args.args[-1]
    controller.check(manual=True)
    controller._process_error(QProcess.ProcessError.FailedToStart)
    assert "Could not" in notify.call_args.args[-1]


def test_update_ready_does_not_restart_or_interrupt_work(controller, monkeypatch, tmp_path):
    controller._finished(updates.UPDATE_READY, QProcess.ExitStatus.NormalExit)
    assert "1.2.3" in controller.action.text()
    assert not controller.button.isHidden()
    notify = Mock()
    monkeypatch.setattr(QMessageBox, "information", notify)
    window = controller.window
    window.running_operations["scan"] = object()
    try:
        controller.button.click()
        assert "active work" in notify.call_args.args[-1]
    finally:
        window.running_operations.clear()
    lock = QLockFile(str(tmp_path / "studio-1234567.lock"))
    assert lock.tryLock(0)
    try:
        controller.offer_restart()
        assert "other copies" in notify.call_args.args[-1]
    finally:
        lock.unlock()
    assert window.close()
    controller.manager.wait_exit_then_apply_updates.assert_not_called()


def test_restart_only_after_confirmation_and_accepted_catalogue_close(controller, monkeypatch):
    controller._finished(updates.UPDATE_READY, QProcess.ExitStatus.NormalExit)
    window = controller.window
    close = Mock(side_effect=[False, True, True])
    monkeypatch.setattr(window, "close_catalogue", close)
    choices = iter(["Later", "Update and Restart", "Update and Restart"])

    def choose(box):
        choice = next(choices)
        next(button for button in box.buttons() if button.text() == choice).click()

    monkeypatch.setattr(QMessageBox, "exec", choose)
    apply = controller.manager.wait_exit_then_apply_updates
    controller.offer_restart()
    close.assert_not_called()
    controller.offer_restart()
    apply.assert_not_called()
    assert not controller.restart_requested
    controller.offer_restart()
    apply.assert_called_once_with(controller.pending, silent=True, restart=True)
