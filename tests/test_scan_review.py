"""Exercise random scanning and the actual desktop review controls offscreen."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox
from annotation_store import MFL_CHANNELS, MFL_RECORD_DTYPE
from desktop_app import ReplayWindow, DataWorker, BandScanWorker, configure_application
from model_result_store import ModelResultStore
from scan_review import ScanReview
from server import MFLDataset, DataLoadCancelled
from spatial_band_detector import sample_ranges, scan_candidates


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
        configure_application(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.csv = self.root / "scan.csv"
        raw = self.root / "raw" / "EX01"
        raw.mkdir(parents=True)
        data = np.zeros(12002, dtype=MFL_RECORD_DTYPE)
        data["index"] = np.r_[np.arange(6001), np.arange(8000, 14001)]
        for name in MFL_CHANNELS:
            data.tofile(raw / (name + ".dat"))
        self.mfl = MFLDataset(raw.parent, 0.01, {}, dict(mfl_segment="EX01", mfl_raw_index=0, mfl_record_pos=0))
        self.addCleanup(self.mfl.segments[0].channels.clear)
        self.service = SimpleNamespace(mfl=self.mfl, dataset_name="test", us=None)
        self.spec = (100, 10, 42)
        self.options = dict(stop_requested=lambda: False, progress=lambda _: None)

    def test_ranges(self):
        for sign in (1, -1):
            self.mfl.direction_sign = sign
            def draw(total, count, seed):
                return sample_ranges(self.mfl, total, count, seed, lambda: None, lambda _: None)
            samples = draw(*self.spec)
            self.assertEqual(samples, draw(*self.spec))
            self.assertNotEqual(samples, draw(100, 10, 123))
            self.assertEqual(len(samples), 10)
            self.assertTrue(all(a["end_m"] <= b["start_m"] for a,b in zip(samples, samples[1:])))
            for s in samples:
                self.assertAlmostEqual(s["end_m"] - s["start_m"], 10)
                lo, hi = sorted([s["start_m"]*sign, s["end_m"]*sign])
                self.assertTrue(hi <= 60 or lo >= 80)
            with self.assertRaises(ValueError):
                draw(130, 10, 1)
            selected = scan_candidates(self.mfl, "test", self.csv, random_sample=self.spec, **self.options)
            self.assertEqual(len(selected), 10)
            self.assertFalse(ModelResultStore(self.csv, self.mfl).predictions)
            self.assertEqual(scan_candidates(self.mfl, "test", self.csv, replay_range=(0, 12*sign),
                                             **self.options), [])
        with self.assertRaises(DataLoadCancelled):
            scan_candidates(self.mfl, "test", self.csv, random_sample=self.spec,
                            stop_requested=lambda: True, progress=lambda _: None)

    def test_review_ui(self):
        config = self.root / "config.json"
        config.write_text('{"dataset":"test","annotation_dir":"annotations"}')
        with patch.object(DataWorker, "start"):
            win = ReplayWindow(config)
        self.addCleanup(win.close)
        win.worker.service = self.service
        win.manifest = dict(range=dict(startM=0, endM=140), mfl=self.mfl.metadata())
        win.resize(1280, 860)
        win.show()
        win.set_tool_page(2)
        scope = win.band_scan_scope
        scope.setEnabled(True)
        scope.setCurrentIndex(scope.findData("random"))
        self.assertEqual((win.sample_km.value(), win.sample_count.value()), (20, 10))
        win.band_scan_mode.setCurrentIndex(1)
        self.assertEqual(scope.findData("random"), -1)
        win.band_scan_mode.setCurrentIndex(0)
        scope.setCurrentIndex(scope.findData("random"))
        win.sample_km.setValue(.1)
        win.band_scan_button.setEnabled(True)
        worker = BandScanWorker(self.service, self.csv, None, random_sample=self.spec)
        worker.run()
        self.assertEqual(len(worker.samples), 10)
        start = worker.samples[0]["start_m"]
        pos = round(start * 100)
        self.csv.write_text(
            "event_id,rail,start_record,end_record,frequency_hint,center_m,sample_number,mfl_segment,peak_anomaly_score\n"
            f"E1,left,{pos+100},{pos+300},weld,{start+2},1,EX01,12\n"
            f"E2,right,{pos+100},{pos+300},vibration_interference,{start+2},1,EX01,15\n")
        win.band_scan_worker = worker
        win.on_band_scan_ready(ModelResultStore(self.csv, self.mfl))
        win.on_band_scan_finished()
        self.app.processEvents()
        panel = win.review_panel
        self.assertEqual(panel.ranges.count(), 10)
        review = panel.review
        self.assertTrue(review.path.exists())
        with patch.object(win, "request_window"):
            QTest.mouseClick(panel.ranges.viewport(), Qt.LeftButton,
                             pos=panel.ranges.visualItemRect(panel.ranges.item(0)).center())
        self.assertAlmostEqual(win.view_range()[0], start)
        panel.switch.click()
        self.app.processEvents()
        self.assertTrue(panel.switch.isChecked())
        animation = panel.switch.animation
        for t, expected in ((50, .12917), (100, .5), (150, .87083)):
            animation.setCurrentTime(t)
            self.assertAlmostEqual(animation.currentValue(), expected, places=4)
        before_reverse = animation.currentValue()
        panel.switch.click()
        self.assertFalse(panel.switch.isChecked())
        self.assertEqual(animation.currentValue(), before_reverse)
        animation.setCurrentTime(0)
        self.assertEqual(animation.currentValue(), 0)
        panel.switch.click()
        animation.setCurrentTime(animation.duration())
        self.assertEqual(animation.currentValue(), 1)
        def click(x, rail, option):
            plot = win.mfl_plot
            g = plot.geometry_info()
            y,h = win.annotation_scope_bounds(g, rail)
            loc = QPoint(round(plot.x_to_pixel(start+x, g)), round(y+h/2))
            seen = []
            def choose(menu, pos):
                seen.extend(action.isEnabled() for action in menu.actions())
                return menu.actions()[option] if seen[option] else None
            with patch.object(QMenu, "exec_", choose):
                QTest.mouseClick(plot, Qt.RightButton, pos=loc)
            return seen
        self.assertFalse(click(4, "right", 2)[2])
        self.assertTrue(click(2, "left", 2)[2])
        self.assertFalse(click(2, "left", 2)[2])
        click(4, "right", 0)
        click(5, "left", 1)
        self.assertEqual(len(review.records), 3)
        self.assertEqual(review.records[0]["event_id"], "E1")
        self.assertEqual(review.records[1]["rail"], "right")
        panel.ranges.item(0).setCheckState(Qt.Checked)
        self.app.processEvents()
        saved = json.loads(review.path.read_text("utf8"))
        self.assertAlmostEqual(saved["reviewed_summary"]["length_km"], 0.01)
        stats = saved["summary"]["overall"]
        self.assertEqual((stats["tp"], stats["fp"], stats["fn"]), (1, 1, 2))
        self.assertEqual((stats["precision"], stats["recall"], stats["f1"]), (.5, .333333, .4))
        self.assertEqual(saved["summary"]["weld"]["fp"], 1)
        self.assertEqual(saved["summary"]["vibration_interference"]["fn"], 1)
        self.assertIsNone(ScanReview(ModelResultStore(self.csv,self.mfl), "test", "1", self.spec,
                                     worker.samples, []).report()["reviewed_summary"]["overall"]["f1"])
        dest = self.root / "自定义结果.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")):
            panel.export()
        self.assertEqual(json.loads(dest.read_text("utf8"))["records"], saved["records"])
        if len(sys.argv) > 1 and sys.argv[1].endswith(".png"):
            win.tool_stack.currentWidget().ensureWidgetVisible(panel.marks, 0, 10)
            win.grab().save(sys.argv[1])
        self.assertEqual(panel.marks.count(), 3)
        self.assertFalse(panel.delete_button.isEnabled())
        with patch.object(win, "center_on") as center:
            QTest.mouseClick(panel.marks.viewport(), Qt.LeftButton,
                             pos=panel.marks.visualItemRect(panel.marks.item(2)).center())
            center.assert_called_with(review.records[0]["x_m"])
        self.assertTrue(panel.delete_button.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            panel.delete_button.click()
        self.assertEqual(json.loads(review.path.read_text("utf8")), saved)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            panel.delete_button.click()
        updated = json.loads(review.path.read_text("utf8"))
        self.assertEqual(updated["records"], saved["records"][1:])
        self.assertEqual(updated["predictions"], saved["predictions"])
        self.assertEqual(updated["summary"]["overall"]["fp"], 0)
        self.assertEqual(updated["reviewed_summary"]["overall"]["tp"], 2)
        self.assertTrue(click(2, "left", 2)[2])
        self.assertEqual(panel.marks.count(), 3)
        # Right-click the text away from the dashed line, on the right rail.
        plot = win.mfl_plot
        g = plot.geometry_info()
        y, _ = win.annotation_scope_bounds(g, "right")
        point = QPoint(round(plot.x_to_pixel(start + 4, g)) + 25, round(y + 12))
        def pick_delete(menu, pos):
            return next(a for a in menu.actions() if a.text().startswith("删除标记"))
        with patch.object(QMenu, "exec_", pick_delete), patch.object(
                QMessageBox, "question", return_value=QMessageBox.Yes):
            QTest.mouseClick(plot, Qt.RightButton, pos=point)
        self.assertEqual([r["rail"] for r in review.records], ["left", "left"])
        self.assertEqual(json.loads(review.path.read_text("utf8"))["summary"]["vibration_interference"]["fn"], 0)
        with patch.object(win, "center_on"), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            panel.marks.setFocus()
            panel.marks.setCurrentRow(1)
            QTest.keyClick(panel.marks, Qt.Key_Delete)
        self.assertEqual(len(review.records), 1)
        self.assertEqual(review.records[0]["event_id"], "E1")
        panel.undo.click()
        self.assertEqual(json.loads(review.path.read_text("utf8"))["records"], [])
        self.assertFalse(panel.delete_button.isEnabled())
        self.assertFalse(panel.undo.isEnabled())
        win.set_band_scan_results(None)
        self.assertFalse(panel.switch.isChecked())
        self.assertIsNone(panel.review)
        win.worker.service = None


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
