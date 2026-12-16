"""Keyboard, mouse-side scope and shared mileage editor regression."""
import os
import sys
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PyQt5.QtWidgets import QApplication, QToolButton
from PyQt5.QtCore import Qt, QPoint, QTimer
from PyQt5.QtTest import QTest
from desktop_app import ReplayWindow, DataWorker
from annotation_store import AnnotationStore

app = QApplication([])
with tempfile.TemporaryDirectory() as folder:
    config = Path(folder) / 'config.json'
    config.write_text(json.dumps(dict(dataset='test', annotation_dir='annotations')))
    with patch.object(DataWorker, 'start'):
        win = ReplayWindow(config)
    win.show()
    win.set_tool_page(1)
    app.processEvents()
    editor = win.annotation_mileage_edit
    editor.setFocus()
    QTest.keyClicks(editor, '1310+694')
    assert win.line_mileage_edit.text() == '1310+694'
    assert [s.value() for s in win.mileage_wheel_sets[0]] == [1, 3, 1, 0, 6, 9, 4]
    with patch.object(win, 'jump_to_line_mileage') as jump:
        QTest.keyClick(editor, Qt.Key_Return)
        assert jump.call_count == 1
    digits = win.mileage_wheel_sets[1]
    digits[-1].setValue(5)
    assert all(e.text() == '1310+695' for e in win.mileage_editors)
    digit_buttons = digits[-1].parentWidget().findChildren(QToolButton)
    digit_buttons[0].click()
    assert digits[-1].value() == 6
    digit_buttons[1].click()
    assert digits[-1].value() == 5
    with patch.object(win, 'jump_to_line_mileage') as jump:
        digits[-1].setFocus()
        QTest.keyClick(digits[-1], Qt.Key_Enter)
        assert jump.call_count == 1
    win.manifest = {'range': {'startM': 0, 'endM': 100}}
    win.annotation_mode = True
    win.annotation_scope_mode_combo.setCurrentIndex(1)
    win.view_x_start = 0
    win.window_width = 6
    win.cursor_timer.stop()
    with patch.object(win, 'set_cursor'):
        for button, scope in [(Qt.LeftButton, 'left'), (Qt.RightButton, 'right')]:
            QTest.mousePress(win.mfl_plot, button, pos=QPoint(120, 50))
            QTest.mouseRelease(win.mfl_plot, button, pos=QPoint(200, 50))
            assert win.annotation_scope_combo.currentData() == scope
            assert win.annotation_range() is not None
    win.annotation_scope_mode_combo.setCurrentIndex(0)
    win.begin_annotation_drag(1, 'right')
    assert win.annotation_scope_combo.currentData() == 'all'
    geo = dict(top=10, plot_height=200)
    left = win.annotation_scope_bounds(geo, 'left')
    right = win.annotation_scope_bounds(geo, 'right')
    assert left[0] + left[1] < right[0]
    assert win.annotation_scope_bounds(geo, 'all') == (10, 200)
    win.annotation_delete_button.setEnabled(True)
    win.mfl_plot.setFocus()
    with patch.object(win, 'delete_selected_annotation') as delete:
        QTest.keyClick(win.mfl_plot, Qt.Key_Delete)
        assert delete.call_count == 1
        editor.setFocus()
        QTest.keyClick(editor, Qt.Key_Delete)
        assert delete.call_count == 1
    win.manifest = None
    with patch.object(AnnotationStore, 'load_event_rows', return_value=[
        dict(annotation_id='A1', rail_scope='left', direction_scope='x'),
        dict(annotation_id='A2', rail_scope='right', direction_scope='xz'),
        dict(annotation_id='A3')]):
        groups = win.annotation_store.load_event_groups()
        assert [g['rail_scope'] for g in groups] == ['left', 'right', 'all']
        assert groups[0]['direction_scope'] == 'x'
    QTimer.singleShot(20, lambda: QTest.keyClick(app.activeModalWidget(), Qt.Key_Return))
    assert win.confirm_annotation_deletion('A1')
    QTimer.singleShot(20, lambda: QTest.keyClick(app.activeModalWidget(), Qt.Key_Escape))
    assert not win.confirm_annotation_deletion('A1')
    win.close()
print('PASS shared editors/wheels, Enter, left/right drag, scoped geometry, Del and text-edit isolation')
