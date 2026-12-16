"""Compact review controls embedded in the feature scan group."""
from pathlib import Path

from PyQt5.QtCore import Qt, QRectF, QPointF, QEasingCurve, QVariantAnimation, QAbstractAnimation
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from scan_review import LABELS


class ReviewSwitch(QCheckBox):
    def __init__(self):
        super().__init__("审阅模式")
        self.setFixedSize(121, 30)
        self.setCursor(Qt.PointingHandCursor)
        curve = QEasingCurve(QEasingCurve.BezierSpline)
        curve.addCubicBezierSegment(
            QPointF(0.42, 0.0), QPointF(0.58, 1.0), QPointF(1.0, 1.0)
        )
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(200)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setEasingCurve(curve)
        self.animation.valueChanged.connect(lambda _: self.update())
        self.toggled.connect(self.animate_toggle)

    def animate_toggle(self, checked):
        # Reverse an in-flight slide without resetting its current position.
        self.animation.setDirection(QAbstractAnimation.Forward if checked else QAbstractAnimation.Backward)
        if self.animation.state() == QAbstractAnimation.Stopped:
            self.animation.start()

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#93c5fd"), 1) if self.hasFocus() else Qt.NoPen)
        progress = self.animation.currentValue()
        p.setBrush(QColor(round(100 - 78 * progress), round(116 + 18 * progress),
                          round(139 - 33 * progress)))
        p.drawRoundedRect(1, 4, 40, 22, 11, 11)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(4 + 18 * progress, 7, 16, 16))
        p.setPen(self.palette().windowText().color())
        p.drawText(48, 0, 73, 30, Qt.AlignLeft | Qt.AlignVCenter, self.text())


class ReviewPanel(QWidget):
    def __init__(self, owner, write_json):
        super().__init__()
        self.owner = owner
        self.write_json = write_json
        self.review = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.ranges = QListWidget()
        self.ranges.setAccessibleName("随机扫描区段")
        self.ranges.setFixedHeight(142)
        self.ranges.itemClicked.connect(self.jump)
        self.ranges.itemChanged.connect(self.checked)
        layout.addWidget(QLabel("点击跳转至段首，勾选表示该段已审"))
        layout.addWidget(self.ranges)
        row = QHBoxLayout()
        self.switch = ReviewSwitch()
        self.switch.toggled.connect(self.toggle)
        row.addWidget(self.switch)
        row.addStretch()
        self.undo = QPushButton("撤销")
        self.undo.setToolTip("撤销最近一条审阅记录")
        self.undo.clicked.connect(self.remove_last)
        row.addWidget(self.undo)
        export = QPushButton("导出 JSON")
        export.clicked.connect(self.export)
        row.addWidget(export)
        layout.addLayout(row)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setObjectName("InfoLabel")
        layout.addWidget(self.info)
        self.hide()

    def load(self, review):
        self.switch.setChecked(False)
        self.review = review
        self.ranges.clear()
        self.setVisible(review is not None)
        if review is None:
            return
        for sample in review.samples:
            start, end = sample["start_m"], sample["end_m"]
            relative = f"{start:.2f} ～ {end:.2f} m"
            text = relative
            if sample["start_line_m"] is not None:
                fmt = self.owner.format_line_meters
                text = f'{fmt(sample["start_line_m"])} ～ {fmt(sample["end_line_m"])}'
            item = QListWidgetItem(f'第{sample["number"]}段 · {text}')
            item.setToolTip(f'{sample["mfl_segment"]} · 接头相对里程 {relative}')
            item.setCheckState(Qt.Unchecked)
            self.ranges.addItem(item)
        self.save()

    def checked(self, item):
        if self.review:
            sample = self.review.samples[self.ranges.row(item)]
            sample["reviewed"] = item.checkState() == Qt.Checked
            self.save()

    def jump(self, item):
        if self.owner.playing:
            self.owner.toggle_play()
        self.owner.set_position(self.review.samples[self.ranges.row(item)]["start_m"])

    def toggle(self, enabled):
        if enabled:
            self.owner.annotation_mode_button.setChecked(False)
            self.owner.measure_button.setChecked(False)
            self.owner.band_scan_source_check.setChecked(True)
            if self.owner.playing:
                self.owner.toggle_play()
            self.owner.statusBar().showMessage("审阅模式已开启，在漏磁信号上右键标记漏报或误报。", 6000)
        self.owner.update_timeline()
        self.owner.us_plot.update()
        self.owner.mfl_plot.update()

    def save(self):
        report = self.review.report()
        stats = report["summary"]["overall"]
        score = report["reviewed_summary"]["overall"]["f1"]
        f1 = "—" if score is None else f'{score:.1%}'
        self.info.setText(f'已审 {report["reviewed_count"]}/{len(self.review.samples)} 段 · '
                          f'已审段 F1 {f1}\n'
                          f'总报 {stats["reported"]} 处 · 漏报 {stats["fn"]} 处 · 误报 {stats["fp"]} 处')
        self.undo.setEnabled(bool(self.review.records))
        self.owner.mfl_plot.update()
        try:
            self.write_json(self.review.path, report)
            self.info.setToolTip(f"自动保存至 {self.review.path}")
        except OSError as exc:
            self.info.setText(self.info.text() + "\n自动保存失败，请手动导出 JSON")
            QMessageBox.warning(self, "审阅记录未保存", f"{exc}\n请在切换数据或重新扫描前手动导出 JSON。")

    def export(self):
        name, _ = QFileDialog.getSaveFileName(self, "导出审阅结果", str(self.review.path), "JSON 文件 (*.json)")
        if not name:
            return
        path = Path(name)
        if path.suffix.lower() != ".json":
            path = Path(name + ".json")
            if path.exists() and QMessageBox.question(self, "覆盖文件", f"是否覆盖 {path}？") != QMessageBox.Yes:
                return
        try:
            self.write_json(path, self.review.report())
            self.owner.statusBar().showMessage(f"审阅结果已导出至 {path}", 8000)
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    def remove_last(self):
        if self.review.records:
            self.review.records.pop()
            self.save()

    def context_menu(self, x, rail, pos, tolerance):
        review = self.review
        if not review.sample_at(x):
            self.owner.statusBar().showMessage("此处不在抽样范围内，请点击列表中的区段跳转。", 5000)
            return
        if self.owner.playing:
            self.owner.toggle_play()
        menu = QMenu(self)
        menu.setStyleSheet("QMenu {background:#162331;color:#edf3fc;border:1px solid #546375;}"
                           "QMenu::item {padding:7px 22px;} QMenu::item:selected {background:#245787;}"
                           "QMenu::item:disabled {color:#8495a8;}")
        actions = {menu.addAction("振动漏报"): ("vibration_interference", None),
                   menu.addAction("焊缝漏报"): ("weld", None)}
        candidates = review.candidates(x, rail, tolerance) if self.owner.band_scan_source_check.isChecked() else []
        flagged = {r["event_id"] for r in review.records}
        if len(candidates) > 1:
            sub = menu.addMenu("误报")
            for p in candidates:
                action = sub.addAction(f'{LABELS[p["feature"]]} · {p["center_m"]:.3f} m')
                action.setEnabled(p["event_id"] not in flagged)
                actions[action] = (p["feature"], p)
        else:
            action = menu.addAction("误报")
            action.setEnabled(bool(candidates) and candidates[0]["event_id"] not in flagged)
            if candidates:
                p = candidates[0]
                actions[action] = (p["feature"], p)
        removals = {}
        for r in review.records:
            if r["rail"] == rail and (abs(r["x_m"] - x) <= tolerance
                                      or any(r["event_id"] == p["event_id"] for p in candidates)):
                if not removals:
                    menu.addSeparator()
                removals[menu.addAction(f'撤销{r["label"]} · {r["x_m"]:.3f} m')] = r
        action = menu.exec_(pos)
        menu.deleteLater()
        if not action or review is not self.review:
            return
        if action in removals:
            review.records.remove(removals[action])
        elif action in actions:
            try:
                review.mark(x, rail, *actions[action])
            except ValueError as exc:
                self.owner.statusBar().showMessage(str(exc), 5000)
                return
        else:
            return
        self.save()

    def draw(self, painter, geometry):
        if not self.switch.isChecked() or not self.review:
            return
        low, high = self.owner.view_range()
        pixel = self.owner.mfl_plot.x_to_pixel
        left, top = geometry["left"], geometry["top"]
        width, height = geometry["plot_width"], geometry["plot_height"]
        painter.save()
        painter.setClipRect(QRectF(left, top, width, height))
        painter.setPen(QPen(QColor("#32c99b"), 3))
        for s in self.review.samples:
            if s["start_m"] < high and s["end_m"] > low:
                painter.drawLine(int(pixel(max(s["start_m"], low), geometry)), int(top + 2),
                                 int(pixel(min(s["end_m"], high), geometry)), int(top + 2))
        for r in self.review.records:
            if low <= r["x_m"] <= high:
                x = pixel(r["x_m"], geometry)
                y, h = self.owner.annotation_scope_bounds(geometry, r["rail"])
                color = QColor("#e45454" if r["kind"] == "false_alarm" else "#d48a16")
                painter.setPen(QPen(color, 2, Qt.DashLine))
                painter.drawLine(round(x), round(y), round(x), round(y + h))
                size = painter.fontMetrics().horizontalAdvance(r["label"]) + 12
                rect = QRectF(max(left, min(x, left + width - size)), y + 5, size, 21)
                painter.fillRect(rect, color)
                painter.setPen(QColor("white"))
                painter.drawText(rect, Qt.AlignCenter, r["label"])
        painter.restore()
