"""Research-only real Qt phase reproduction; no product or release condition change."""
import os
import time
import pytest

@pytest.fixture
def qt_app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM",os.environ.get("QT_QPA_PLATFORM") or "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])

def test_real_periodic_hover_timer_phase_changes_old_175ms_expectation(qt_app,monkeypatch):
    from PySide6.QtCore import QEvent,QPoint
    from PySide6.QtGui import QCursor
    from PySide6.QtTest import QSignalSpy,QTest
    from PySide6.QtWidgets import QWidget
    from auto_game_unified.desktop_qt import brand
    from auto_game_unified.desktop_qt.floating import FloatingRunner
    from auto_game_unified.tests.test_v65_run_strip import ROUTES
    monkeypatch.setattr(brand,"motion_enabled",lambda: True)

    def sample(late):
        start=qt_app.primaryScreen().availableGeometry().topLeft()+QPoint(30,60)
        runner=FloatingRunner(start.toTuple())
        try:
            runner.start_run(ROUTES)
            runner.append_log("10:20:30 进入路线")
            runner.show_strip()
            qt_app.processEvents()
            QTest.mouseMove(runner.panel,QPoint(60,40))
            bubble=runner.panel.findChild(QWidget,"runStripBubble")
            log=runner.panel.findChild(QWidget,"runStripLogBubble")
            QTest.qWait(390)
            assert bubble.isVisible() and log.isVisible()
            timer=runner.panel._close_timer
            assert timer.interval()==160
            QCursor.setPos(bubble.frameGeometry().topLeft()-QPoint(3,3))
            spy=QSignalSpy(timer.timeout)
            qt_app.sendEvent(runner.panel,QEvent(QEvent.Leave))
            assert spy.count() or spy.wait(1000)
            assert bubble.isVisible() and log.isVisible() and timer.isActive()
            if late:
                deadline=time.monotonic()+1
                while not 0<timer.remainingTime()<=20:
                    assert time.monotonic()<deadline
                    QTest.qWait(2)
                    assert bubble.isVisible() and log.isVisible()
            before=timer.remainingTime()
            outside=QSignalSpy(timer.timeout)
            QCursor.setPos(start-QPoint(20,40))
            started=time.perf_counter()
            QTest.qWait(175)
            actual=(time.perf_counter()-started)*1000
            visible=bubble.isVisible() and log.isVisible()
            print("HOVER_PHASE",{"late":late,"remaining_before_leave_ms":before,
                                 "actual_wait_ms":actual,"visible_after_old_175ms":visible,
                                 "outside_timer_fires":outside.count()},flush=True)
            QTest.qWait(250)
            assert not bubble.isVisible() and not log.isVisible()
            return before,actual,visible
        finally:
            runner.hide_all()
            runner.animation.stop()

    early=[sample(False) for _ in range(3)]
    late=[sample(True) for _ in range(3)]
    assert any(rem>=100 and vis for rem,_,vis in early),"early phase did not show expected visibility"
    assert any(0<rem<=20 and not vis for rem,_,vis in late),"late phase did not reproduce old unsafe timing assumption"
