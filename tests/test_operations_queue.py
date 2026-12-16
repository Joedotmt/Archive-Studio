from __future__ import annotations

import pytest
from types import SimpleNamespace

from jvvv.operations_queue import Operation, OperationDisks, OperationsQueue


def test_scan_graph_follows_selection_collapse_and_reopen(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from jvvv.operations_ui import OperationsDialog
    from jvvv.app import MainWindow
    from jvvv.scan_graph import ScanProgressLabel, ScanReadDisplay
    from jvvv.scanner import ScanReadHistory

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    now = 0.0
    monkeypatch.setattr("jvvv.scanner.time", SimpleNamespace(monotonic=lambda: now))
    histories = {"a": ScanReadHistory(), "b": ScanReadHistory()}
    for tick in range(8):
        now = tick / 8
        histories["a"].record(35_000_000)
        histories["b"].record(400_000_000)
    jobs = [
        Operation("queued", "scan", "q", "Waiting"),
        Operation("a", "scan", "a", "Drive A", state="running"),
        Operation("b", "scan", "b", "Drive B", state="running"),
    ]
    now = 1.125
    displays = {key: ScanReadDisplay(history) for key, history in histories.items()}
    display = displays["b"]
    dialog = OperationsDialog()
    try:
        dialog.refresh(jobs, True, scan_displays=displays)
        dialog.show()
        app.processEvents()
        assert dialog.graph.isVisible()
        assert dialog.graph_rate.text() == "280.0 MB/s"
        assert dialog.graph_bytes.text() == "280,000,000 bytes read"
        assert dialog.graph.height() >= 200
        expanded_height = dialog.height()
        dialog.graph_toggle.click()
        assert dialog.graph.isHidden() and dialog.height() < expanded_height
        pending = dialog.tables["Pending"]
        pending.selectRow(2)
        assert dialog.graph.isHidden() and dialog.graph_rate.text() == "3.2 GB/s"
        dialog.set_job_progress("b", "Reading file", 0, 0)
        dialog.close()
        histories["b"].record(4200)
        now = 2.25
        display.advance()
        dialog.show()
        dialog.graph_toggle.click()
        assert dialog.graph.isVisible() and dialog.graph_rate.text() == "4.2 KB/s"
        assert dialog.graph_bytes.text() == "3,200,004,200 bytes read"
        histories["b"].record(840_000_000)
        now = 2.4375
        message = "Hashing SHA-256 · 4,040,004,200 bytes read · Footage/clip.mov · 3 files catalogued"
        dialog.set_job_progress("b", message, 0, 0)
        window = SimpleNamespace(operation_progress_label=ScanProgressLabel(dialog), operations_dialog=dialog,
                                 running_operations={"b": SimpleNamespace(read_display=display)})
        MainWindow._show_queued_progress(window, message, operation=jobs[2])
        display.advance()
        assert dialog.graph_bytes.text() == "3,620,004,200 bytes read"
        assert dialog.graph_rate.text() == "420.0 MB/s"
        assert dialog.graph.display.rate == 420_000_000
        animated_message = message.replace("4,040,004,200", "3,620,004,200")
        assert dialog.detail.text() == animated_message
        assert dialog.progress.text() == window.operation_progress_label.text() == f"{jobs[2].title} · {animated_message}"
        middle_frame = dialog.graph.grab().toImage()
        now = 2.5
        display.advance()
        final_frame = dialog.graph.grab().toImage()
        assert final_frame != middle_frame
        assert dialog.graph.display.rate == 840_000_000
        assert dialog.detail.text() == message
        assert dialog.graph_bytes.text() == "4,040,004,200 bytes read"
        assert dialog.graph_rate.text() == "840.0 MB/s"
        now = 3.4375
        display.advance()
        assert dialog.graph_bytes.text() == "4,040,004,200 bytes read"
        assert dialog.graph_rate.text() == "420.0 MB/s"
        displays["a"].advance()
        pending.selectRow(1)
        assert dialog.graph_bytes.text() == "280,000,000 bytes read"
        assert dialog.graph_rate.text() == "0 B/s"
        pending.selectRow(0)
        assert dialog.graph_header.isHidden()
        pending.selectRow(2)
        dialog.set_job_progress("b", "Reading file", 0, 0)
        display.advance()
        assert dialog.detail.text() == "Reading file"
        dialog.refresh(jobs[:1], False)
        assert dialog.graph.isHidden() and dialog.graph_header.isHidden()
    finally:
        dialog.close()


def test_read_display_crosses_sample_boundaries_without_holds_or_trace_jumps(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from jvvv.scan_graph import ScanReadDisplay, ScanReadGraph
    from jvvv.scanner import ScanReadHistory

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    now = 0.0
    monkeypatch.setattr("jvvv.scanner.time", SimpleNamespace(monotonic=lambda: now))
    history = ScanReadHistory()
    display = ScanReadDisplay(history)
    graph = ScanReadGraph()
    graph.display = display
    graph.resize(820, 240)
    # Fill the entire viewport so advancing a bucket also expires its oldest point.
    for tick in range(500):
        now = tick / 8
        history.record(1000 if tick % 16 < 8 else 3000)
    counts = []
    for offset in range(16):
        now = 62.375 + offset / 64
        if offset == 8:
            history.record(3000)
        display.advance()
        counts.append(display.bytes_read)
    assert all(later > earlier for earlier, later in zip(counts, counts[1:]))
    now = 62.625 - 1e-10
    display.advance()
    before = graph.grab().toImage()
    now = 62.625
    display.advance()
    assert graph.grab().toImage() == before


def test_queue_persists_order_and_requires_apply_after_interruption(tmp_path):
    queue = OperationsQueue(tmp_path, "catalogue")
    first = queue.add("scan", {"uuid": "drive-a"}, "Drive A")
    dependent = queue.add("archive", {"uuid": "drive-a"}, "Drive A", source="Project A", requires=first.id)
    independent = queue.add("scan", {"uuid": "drive-b"}, "Drive B")

    with pytest.raises(ValueError, match="required scan"):
        queue.move(dependent.id, -1)
    with pytest.raises(ValueError, match="dependent archive"):
        queue.remove(first.id)
    queue.move(independent.id, -1)
    queue.apply()
    queue.set_state(first.id, "running")

    recovered = OperationsQueue(tmp_path, "catalogue")
    assert [job.id for job in recovered.jobs] == [first.id, independent.id, dependent.id]
    assert recovered.get(first.id).state == "paused"
    ready = lambda _: ("ready", "")
    assert recovered.next_ready(ready).id == independent.id
    recovered.set_state(independent.id, "completed")
    assert recovered.next_ready(ready) is None
    recovered.apply()
    assert recovered.next_ready(ready).id == first.id
    recovered.set_state(first.id, "warning")
    assert recovered.next_ready(ready).id == dependent.id


def test_pending_jobs_can_move_past_completed_history(tmp_path):
    queue = OperationsQueue(tmp_path, "catalogue")
    first = queue.add("scan", {"uuid": "drive-a"}, "Drive A")
    completed = queue.add("scan", {"uuid": "drive-b"}, "Drive B")
    last = queue.add("scan", {"uuid": "drive-c"}, "Drive C")
    queue.set_state(completed.id, "completed", "Completed earlier")
    queue.move(last.id, -1)
    assert [job.id for job in queue.jobs] == [last.id, completed.id, first.id]
    queue.apply()
    assert queue.get(completed.id).state == "completed"
    assert queue.get(completed.id).detail == "Completed earlier"
    assert queue.apply_count(active=True) == 0
    queue.set_state(last.id, "running")
    queue.move(first.id, -1)
    queue.move(last.id, 1)
    assert [job.id for job in queue.jobs] == [last.id, completed.id, first.id]


def test_queue_allows_shared_qnap_reads_and_keeps_destination_disks_exclusive():
    first = OperationDisks((7, 1), (7, 7), True, True)
    second = OperationDisks((7, 2), (7, 7), True, True)
    assert not first.conflicts_with(second)
    assert first.conflicts_with(OperationDisks((7, 1)))
    assert first.conflicts_with(OperationDisks((7, 7)))
    assert first.conflicts_with(OperationDisks(None))
    assert first.conflicts_with(OperationDisks((7, 2), (7, 7), True, False))

def test_queue_manager_sorts_by_status_and_edits_the_right_clicked_row(monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu, QPushButton

    from jvvv import operations_ui

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    dialog = operations_ui.OperationsDialog()
    states = ("queued", "ready", "running", "waiting", "relink", "paused", "failed", "completed", "warning")
    jobs = [
        Operation(state, "scan", state, state, state=state, detail=f"Details for {state}")
        for state in states
    ]
    seen = []
    invoked = []
    choice = "Move Up"

    class TestMenu(QMenu):
        def exec(self, _point):
            actions = {action.text(): action for action in self.actions()}
            seen.append(set(actions))
            actions[choice].trigger()

    monkeypatch.setattr(operations_ui, "QMenu", TestMenu)
    dialog.move_requested.connect(lambda job_id, offset: invoked.append(("move", job_id, offset)))
    dialog.retry_requested.connect(lambda job_id: invoked.append(("retry", job_id)))
    dialog.preview_failures_requested.connect(lambda: invoked.append(("preview",)))

    try:
        dialog.refresh(jobs, active=True, preview_failure_job_id="warning")
        dialog.show()
        app.processEvents()
        assert list(dialog.tables) == ["Pending", "Failed", "Completed"]
        assert [table.rowCount() for table in dialog.tables.values()] == [6, 1, 2]
        assert {button.text() for button in dialog.findChildren(QPushButton)} == {"Apply", "Pause Queue"}

        pending = dialog.tables["Pending"]
        assert [pending.item(row, 3).text() for row in range(pending.rowCount())] == [
            "Queued", "Ready", "Running", "Waiting for Drive", "Relink Required", "Paused",
        ]
        pending.selectRow(0)
        pending.customContextMenuRequested.emit(pending.visualItemRect(pending.item(1, 0)).center())
        assert seen[-1] == {"Move Up", "Remove"}
        assert invoked[-1] == ("move", "ready", -1)
        pending.scrollToBottom()
        blank = QPoint(10, pending.viewport().height() - 5)
        assert not pending.indexAt(blank).isValid()
        QTest.mouseClick(pending.viewport(), Qt.MouseButton.LeftButton, pos=blank)
        assert pending.currentRow() == -1
        assert dialog.detail.text() == "No task selected."
        dialog.refresh(jobs, active=True, preview_failure_job_id="warning")
        assert pending.currentRow() == -1

        failed = dialog.tables["Failed"]
        choice = "Retry"
        dialog.tabs.setCurrentWidget(failed)
        failed.customContextMenuRequested.emit(failed.visualItemRect(failed.item(0, 0)).center())
        assert seen[-1] == {"Retry", "Remove"}
        assert invoked[-1] == ("retry", "failed")
        assert dialog.detail.text() == "Details for failed"

        completed = dialog.tables["Completed"]
        choice = "Preview Failures"
        dialog.tabs.setCurrentWidget(completed)
        completed.customContextMenuRequested.emit(completed.visualItemRect(completed.item(1, 0)).center())
        assert seen[-1] == {"Preview Failures", "Remove"}
        assert invoked[-1] == ("preview",)
    finally:
        dialog.close()
