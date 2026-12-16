"""Event-based audit of sampled MFL scans. All distances use replay metres."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from datetime import datetime, timezone

import spatial_band_detector as detector


LABELS = {"weld": "焊缝", "vibration_interference": "振动"}


def now():
    return datetime.now(timezone.utc).isoformat()


def metrics(reported: int, missed: int, false: int, km: float) -> dict:
    tp = reported - false
    actual = tp + missed

    def ratio(a, b):
        return round(a / b, 6) if b else None

    return dict(reported=reported, confirmed=actual, tp=tp, fp=false, fn=missed,
                precision=ratio(tp, reported), recall=ratio(tp, actual),
                f1=ratio(2 * tp, reported + actual), miss_rate=ratio(missed, actual),
                false_discovery_rate=ratio(false, reported),
                false_per_km=ratio(false, km), missed_per_km=ratio(missed, km))


class ScanReview:
    def __init__(self, store, dataset, version, sample_spec, samples, segments):
        self.mfl = store.mfl_dataset
        self.path = store.path.with_name(store.path.stem + "_审阅.json")
        self.samples = [dict(s, reviewed=False) for s in samples]
        self.created_at = now()
        self.records = []
        self.events = []
        self.lines = {s["name"]: s.get("lineMileage", {}) for s in segments}
        total, count, seed = sample_spec
        self.parameters = dict(
            app_version=version, dataset=dataset, scan_csv=store.path.name,
            method="spatial_band_energy_ratio", total_km=total / 1000,
            segment_count=count, segment_length_m=total / count, seed=seed,
            scale_m_per_unit=self.mfl.scale_m_per_unit,
            direction_sign=self.mfl.direction_sign, joint_global_units=float(self.mfl.joint_global_units),
            step_m=detector.STEP_M, max_source_gap_m=detector.MAX_SOURCE_GAP_M,
            window_m={code: width for code, _, width in detector.RULES},
            vote_threshold=detector.VOTE_THRESHOLD, channel_vote_count=8,
            weld_high_band_ratio_min=detector.WELD_HIGH_MIN,
            vibration_low_band_ratio_min=detector.VIBRATION_LOW_MIN,
            vibration_high_band_ratio_min=detector.VIBRATION_HIGH_MIN,
            vibration_high_band_ratio_max=detector.VIBRATION_HIGH_MAX,
            vibration_cross_side_promotion_low_ratio_min=detector.WEAK_LOW_MIN,
            vibration_cross_side_promotion_high_ratio_max=detector.WEAK_HIGH_MAX,
            vibration_cross_side_promotion_distance_m=detector.PROMOTION_DISTANCE_M,
        )
        for s in self.samples:
            for end in ("start", "end"):
                s[end + "_line_m"] = self.line_m(s, s[end + "_m"])
        for p in store.predictions:
            row = p["source_row"]
            self.events.append(dict(
                event_id=p["prediction_id"], number=int(row["sample_number"]),
                feature=p["frequency_hint"], rail=row["rail"], mfl_segment=row["mfl_segment"],
                start_m=p["x_start_m"], end_m=p["x_end_m"], center_m=float(row["center_m"]),
                start_record=p["start_record"], end_record=p["end_record"],
            ))

    def line_m(self, sample, x):
        line = self.lines.get(sample["mfl_segment"], {})
        if not line.get("available"):
            return None
        seg = self.mfl.segment_by_name[sample["mfl_segment"]]
        delta = x * self.mfl.direction_sign + (
            self.mfl.joint_global_units - seg.global_start_units) * self.mfl.scale_m_per_unit
        return round(float(line["startKm"] * 1000 + delta * line["directionSign"]), 3)

    def sample_at(self, x):
        return next((s for s in self.samples if s["start_m"] <= x < s["end_m"]), None)

    def candidates(self, x, rail, tolerance):
        sample = self.sample_at(x)
        if not sample:
            return []
        return sorted((p for p in self.events if p["number"] == sample["number"]
                       and p["rail"] == rail and p["start_m"] - tolerance <= x <= p["end_m"] + tolerance),
                      key=lambda p: abs(p["center_m"] - x))

    def mark(self, x, rail, feature, candidate=None):
        sample = self.sample_at(x)
        if not sample or rail not in ("left", "right") or feature not in LABELS:
            raise ValueError("请在已抽取的漏磁区段内标记。")
        event_id = None
        if candidate is not None:
            event_id = candidate["event_id"]
            if (candidate not in self.events or candidate["number"] != sample["number"]
                    or candidate["rail"] != rail or candidate["feature"] != feature):
                raise ValueError("误报与当前区段或股别不匹配。")
            if any(r["event_id"] == event_id for r in self.records):
                raise ValueError("这条候选已记录为误报。")
        elif any(r["kind"] == "miss" and r["number"] == sample["number"]
                 and r["rail"] == rail and r["feature"] == feature
                 and abs(r["x_m"] - x) < detector.STEP_M for r in self.records):
            raise ValueError("此处已有同类漏报记录。")

        seg = self.mfl.segment_by_name[sample["mfl_segment"]]
        index = seg.channels["leftxchannel1"]["index"]
        raw = (self.mfl.joint_global_units - seg.global_start_units + seg.first_index
               + x * self.mfl.direction_sign / self.mfl.scale_m_per_unit)
        pos = bisect_left(index, raw)
        nearest = min((min(pos, len(index) - 1), max(0, pos - 1)), key=lambda i: abs(int(index[i]) - raw))
        self.records.append(dict(
            kind="false_alarm" if candidate else "miss", feature=feature,
            label=LABELS[feature] + ("误报" if candidate else "漏报"), event_id=event_id,
            number=sample["number"], mfl_segment=seg.name, rail=rail, x_m=x,
            line_m=self.line_m(sample, x), record_position=nearest,
            dat_index=int(index[nearest]), created_at=now(),
        ))

    def report(self):
        reported = Counter((p["number"], p["feature"]) for p in self.events)
        flags = Counter((r["number"], r["feature"], r["kind"]) for r in self.records)

        def summarize(rows):
            km = sum(s["end_m"] - s["start_m"] for s in rows) / 1000
            totals = Counter()
            by_type = {}
            for feature in LABELS:
                keys = [(s["number"], feature) for s in rows]
                counts = dict(reported=sum(reported[k] for k in keys),
                              missed=sum(flags[k + ("miss",)] for k in keys),
                              false=sum(flags[k + ("false_alarm",)] for k in keys))
                totals.update(counts)
                by_type[feature] = metrics(**counts, km=km)
            return dict(length_km=round(km, 9), overall=metrics(**totals, km=km), **by_type)

        completed = [s for s in self.samples if s["reviewed"]]
        return dict(
            schema="mfl-review-1", created_at=self.created_at, updated_at=now(),
            parameters=self.parameters, labels=LABELS,
            review_complete=len(completed) == len(self.samples), reviewed_count=len(completed),
            notes="左右股按事件分别计数。未标误报的候选按命中计算，未全部勾选已审前为暂估。"
                  "类别判错需同时标原类别误报和实际类别漏报。比率为 0~1，分母为零时为 null。"
                  "fp 为误报，fn 为漏报，tp 为命中。无真阴性计数，不计算总体准确率。"
                  "x_m 为接头相对米数，line_m 为线路米数，record_position 从 0 开始。",
            summary=summarize(self.samples), reviewed_summary=summarize(completed),
            segments=[dict(s, summary=summarize([s])) for s in self.samples],
            records=self.records, predictions=self.events,
        )
