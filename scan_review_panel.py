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
        header = QHBoxLayout()
        self.mark_count = QLabel("审阅标记")
        header.addWidget(self.mark_count)
        header.addStretch()
        self.delete_button = QPushButton("删除标记")
        self.delete_button.setToolTip("选中一条审阅标记后点击删除，或按 Del")
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.delete_selected)
        header.addWidget(self.delete_button)
        layout.addLayout(header)
        self.marks = QListWidget()
        self.marks.setAccessibleName("审阅标记")
        self.marks.setToolTip("点击跳转到标记位置，按 Del 删除所选标记")
        self.marks.setFixedHeight(102)
        self.marks.currentRowChanged.connect(self.select_mark)
        layout.addWidget(self.marks)
        self.hide()

    def load(self, review):
        self.switch.setChecked(False)
        self.review = review
        self.ranges.clear()
        self.marks.clear()
        self.delete_button.setEnabled(False)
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

    def mark_text(self, record):
        rail = "左股" if record["rail"] == "left" else "右股"
        mileage = (self.owner.format_line_meters(record["line_m"]) if record["line_m"] is not None
                   else f'{record["x_m"]:.3f} m')
        return f'第{record["number"]}段 · {rail} · {record["label"]} · {mileage}'

    def refresh_marks(self):
        records = self.review.records
        self.marks.blockSignals(True)
        self.marks.clear()
        for record in reversed(records):
            item = QListWidgetItem(self.mark_text(record))
            item.setToolTip(f'{item.text()}\n{record["mfl_segment"]} · 接头相对里程 {record["x_m"]:.3f} m')
            self.marks.addItem(item)
        self.marks.blockSignals(False)
        self.marks.setVisible(bool(records))
        self.mark_count.setText(f"审阅标记（{len(records)}）")
        self.delete_button.setEnabled(False)
        self.undo.setEnabled(bool(records))

    def select_mark(self, row):
        self.delete_button.setEnabled(row >= 0)
        if row < 0 or not self.review:
            return
        record = self.review.records[-1 - row]
        self.switch.setChecked(True)
        if self.owner.playing:
            self.owner.toggle_play()
        self.ranges.setCurrentRow(record["number"] - 1)
        self.owner.center_on(record["x_m"])

    def delete_selected(self):
        row = self.marks.currentRow()
        if self.review and 0 <= row < len(self.review.records):
            self.delete_mark(self.review.records[-1 - row])

    def delete_mark(self, record):
        review = self.review
        answer = QMessageBox.question(
            self, "删除审阅标记", f"确定删除这条审阅标记吗？\n{self.mark_text(record)}\n"
            "删除后会重新统计，原始扫描结果不变。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self.review is review and record in review.records:
            review.records.remove(record)
            self.save()

    def save(self):
        report = self.review.report()
        stats = report["summary"]["overall"]
        score = report["reviewed_summary"]["overall"]["f1"]
        f1 = "—" if score is None else f'{score:.1%}'
        self.info.setText(f'已审 {report["reviewed_count"]}/{len(self.review.samples)} 段 · '
                          f'已审段 F1 {f1}\n'
                          f'总报 {stats["reported"]} 处 · 漏报 {stats["fn"]} 处 · 误报 {stats["fp"]} 处')
        if self.marks.count() != len(self.review.records) or not self.review.records:
            self.refresh_marks()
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

    def label_rect(self, record, geometry, x, top):
        left = geometry["left"]
        size = self.owner.mfl_plot.fontMetrics().horizontalAdvance(record["label"]) + 12
        return QRectF(max(left, min(x, left + geometry["plot_width"] - size)), top + 5, size, 21)

    def context_menu(self, x, rail, pos, tolerance, local_pos):
        review = self.review
        geometry = self.owner.mfl_plot.geometry_info()
        top, _ = self.owner.annotation_scope_bounds(geometry, rail)
        low, high = self.owner.view_range()
        candidates = review.candidates(x, rail, tolerance) if self.owner.band_scan_source_check.isChecked() else []
        hits = []
        for record in reversed(review.records):
            if record["rail"] != rail:
                continue
            px = self.owner.mfl_plot.x_to_pixel(record["x_m"], geometry)
            on_label = (low <= record["x_m"] <= high and
                        self.label_rect(record, geometry, px, top).contains(QPointF(local_pos)))
            if (on_label or abs(record["x_m"] - x) <= tolerance
                    or any(record["event_id"] == p["event_id"] for p in candidates)):
                hits.append(record)
        inside = review.sample_at(x) is not None
        if not inside and not hits:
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
        for action in actions:
            action.setEnabled(inside)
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
        if hits:
            menu.addSeparator()
            for record in hits:
                removals[menu.addAction("删除标记 · " + self.mark_text(record))] = record
        action = menu.exec_(pos)
        menu.deleteLater()
        if not action or review is not self.review:
            return
        if action in removals:
            self.delete_mark(removals[action])
            return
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
                rect = self.label_rect(r, geometry, x, y)
                painter.fillRect(rect, color)
                painter.setPen(QColor("white"))
                painter.drawText(rect, Qt.AlignCenter, r["label"])
        painter.restore()
