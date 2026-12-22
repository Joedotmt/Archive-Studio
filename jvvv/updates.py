"""Velopack download, confirmation and safe restart for Archive Studio."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QObject, QProcess, QTimer, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton


REPOSITORY = "https://github.com/Joedotmt/Archive-Studio"
PACKAGE_ID = "Joedotmt.ArchiveStudio"
UPDATE_READY = 10
CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000


def _manager():
    import velopack

    return velopack.UpdateManager(velopack.GithubSource(REPOSITORY, prerelease=False))


def download_update(*, manager_factory=None) -> int:
    """Run network and delta work in a child process with no catalogue access."""
    try:
        manager = _manager() if manager_factory is None else manager_factory()
        update = manager.check_for_updates()
        if update is None:
            return 0
        target = update.TargetFullRelease
        if update.IsDowngrade or target.PackageId != PACKAGE_ID or not target.SHA256:
            return 1
        manager.download_updates(update)
        pending = manager.get_update_pending_restart()
        if pending is None or pending.Version != target.Version or pending.PackageId != PACKAGE_ID:
            return 1
        return UPDATE_READY
    except Exception:
        # A windowed PyInstaller worker has no console. Report failure via exit code.
        return 1


def installed_updater(window):
    if not Path(sys.executable).with_name("sq.version").is_file():
        return None
    try:
        manager = _manager()
        if manager.get_is_portable() or manager.get_app_id() != PACKAGE_ID:
            return None
    except Exception:
        # A damaged installation must not prevent access to a catalogue.
        return None
    QApplication.setApplicationVersion(manager.get_current_version())
    return UpdateController(window, manager, Path(sys.executable).parent.parent)


class UpdateController(QObject):
    def __init__(self, window, manager, installation: Path):
        super().__init__(window)
        self.window = window
        self.manager = manager
        self.installation = installation
        self.pending = None
        self.restart_requested = False
        self.manual = False
        # Velopack may close processes locking the installation. Keep track of
        # other open copies so updating one cannot interrupt another's tape job.
        self.instance_path = installation / f"studio-{os.getpid()}.lock"
        self.instance = QLockFile(str(self.instance_path))
        self.instance.setStaleLockTime(0)
        self.instance.tryLock(0)

        self.action = QAction("Check for Updates…", window)
        self.action.triggered.connect(lambda: self.check(manual=True))
        window.window_menu.insertAction(window.help_action, self.action)
        self.button = QPushButton(window)
        self.button.clicked.connect(self.offer_restart)
        window.statusBar().addPermanentWidget(self.button)
        self.button.hide()

        self.worker = QProcess(self)
        self.worker.finished.connect(self._finished)
        self.worker.errorOccurred.connect(self._process_error)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.worker.kill)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(CHECK_INTERVAL_MS)
        self.startup = QTimer(self)
        self.startup.setSingleShot(True)
        self.startup.timeout.connect(self.check)
        self.startup.start(2000)

    def check(self, manual=False):
        self.startup.stop()
        if self.pending is not None:
            if manual:
                self.offer_restart()
            return
        if self.worker.state() != QProcess.ProcessState.NotRunning:
            return
        self.manual = manual
        self.action.setEnabled(False)
        self.action.setText("Checking for Updates…")
        if manual:
            self.window.statusBar().showMessage("Checking for and downloading updates…", 6000)
        self.timeout.start(30 * 60 * 1000)
        self.worker.start(sys.executable, ["--download-update"])

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._finished(1, QProcess.ExitStatus.CrashExit)

    def _finished(self, code, status):
        self.timeout.stop()
        self.action.setEnabled(True)
        self.action.setText("Check for Updates…")
        if status == QProcess.ExitStatus.NormalExit and code == UPDATE_READY:
            try:
                asset = self.manager.get_update_pending_restart()
            except Exception:
                asset = None
            if asset is not None and asset.PackageId == PACKAGE_ID:
                self.pending = asset
                label = f"Update to {asset.Version} and Restart"
                self.button.setText(label)
                self.button.show()
                self.action.setText(label + "…")
                if self.manual:
                    self.offer_restart()
                return
        if self.manual:
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                message = f"Archive Studio {self.manager.get_current_version()} is up to date."
            else:
                message = "Could not check or download updates from GitHub. Try again later."
            QMessageBox.information(self.window, "Archive Studio Updates", message)

    def _another_instance(self) -> bool:
        if not self.instance.isLocked():
            return True
        for path in self.installation.glob("studio-*.lock"):
            if path != self.instance_path:
                lock = QLockFile(str(path))
                lock.setStaleLockTime(0)
                if not lock.tryLock(0):
                    return True
                lock.unlock()
        return False

    def offer_restart(self):
        if self.pending is None or self.restart_requested:
            return
        window = self.window
        if (window._catalogue_job_running() or window._catalogue_open_in_progress()
                or window._catalogue_close_in_progress or window.operations_timer.isActive()
                or window.search_worker is not None):
            QMessageBox.information(window, "Update Ready", "Finish or pause active work before restarting.")
            return
        if self._another_instance():
            QMessageBox.information(window, "Update Ready", "Close other copies of Archive Studio before updating.")
            return
        box = QMessageBox(window)
        box.setWindowTitle("Update Ready")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"Restart Archive Studio to install version {self.pending.Version}?")
        if self.pending.NotesMarkdown:
            box.setDetailedText(self.pending.NotesMarkdown)
        restart = box.addButton("Update and Restart", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is restart:
            self.restart_requested = True
            try:
                # closeEvent can veto, including at the snapshot prompt.
                window.close()
            finally:
                self.restart_requested = False

    def prepare_exit(self) -> bool:
        """Only arm the external updater after normal catalogue shutdown succeeded."""
        if self.restart_requested:
            try:
                if self._another_instance():
                    raise RuntimeError("Close other copies of Archive Studio first.")
                self.manager.wait_exit_then_apply_updates(self.pending, silent=True, restart=True)
            except Exception as exc:
                QMessageBox.warning(self.window, "Update Failed", f"Could not start the updater.\n\n{exc}")
                return False
        self.manual = False
        self.startup.stop()
        self.timer.stop()
        self.timeout.stop()
        if self.worker.state() != QProcess.ProcessState.NotRunning:
            self.worker.kill()
            self.worker.waitForFinished(2000)
        self.instance.unlock()
        return True
