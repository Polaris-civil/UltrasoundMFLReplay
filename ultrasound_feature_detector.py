"""Locate B-scan welds, cracks, joints and rail holes using ultrasound alone."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from model_result_store import ULTRASOUND_SCAN_METHOD, write_scan_results
from server import DataLoadCancelled, UltrasoundDataset


BIN_M = 0.02
BLOCK_BINS = 2500
WELD_WIDTH_BINS = 18
WELD_SUPPORT_BINS = 8
CRACK_NEAR_BINS = 2
WAIST_TOP = 40 / 200
WAIST_BOTTOM = 174 / 200
JOINT_RADIUS_BINS = 55
GATES = {
    "dat": ((2, 3, 4, 10, 11, 12), (17, 18), (6, 14), (1, 9, 16, 23), (5, 13, 0, 8)),
    "cache": ((1, 2, 3, 7, 8, 9), (13, 14, 16, 17), (19, 20), (6, 12, 15, 18), (4, 10, 5, 11)),
}
FIELDS = (
    "event_id", "dataset", "method", "feature", "us_track", "us_source_format", "us_offset_m",
    "x_start_m", "x_end_m", "depth_top_fraction", "depth_bottom_fraction", "peak_anomaly_score",
    "head_gates", "waist_gates", "foot_gates", "loss_gates", "candidate_reason",
)


@dataclass
class EchoEvidence:
    gates: list[int]
    count: int
    depth_top: float
    depth_bottom: float


@dataclass
class Candidate:
    start: int
    end: int
    score: float
    head: EchoEvidence
    waist: EchoEvidence
    foot: EchoEvidence
    loss: EchoEvidence
    reason: str


NO_ECHOES = EchoEvidence([], 0, np.inf, -np.inf)


def _runs(bins: np.ndarray, max_step: int) -> list[np.ndarray]:
    return np.split(bins, np.flatnonzero(np.diff(bins) > max_step) + 1) if bins.size else []


def _gate_bins(ultrasound, lower, upper, offset, gate_groups, check_stop, progress):
    first, last = int(np.floor(lower / BIN_M)), int(np.floor(upper / BIN_M)) + 1
    gate_ids = np.array([gate for group in gate_groups for gate in group])
    # Keep the head, foot and loss regions tied to the original 200-code
    # reference height, independent of the playback window's pixel height.
    min_depth = np.repeat((0, 0.08, 0.85, 0.95, WAIST_TOP), [len(group) for group in gate_groups])
    max_depth = np.repeat((0.32, 0.40, np.inf, np.inf, WAIST_BOTTOM), [len(group) for group in gate_groups])
    pieces = {(track, int(gate)): [] for track in (0, 1) for gate in gate_ids}
    for start in range(first, last, BLOCK_BINS):
        check_stop()
        stop = min(last, start + BLOCK_BINS)
        data = ultrasound.window(max(lower, start * BIN_M) - offset, min(upper, stop * BIN_M) - offset,
                                 gates=gate_ids.tolist(), max_records=None)
        if data["count"]:
            x = np.asarray(data["x"]) + offset
            bins = np.floor(x / BIN_M + 1e-9).astype(np.int64)
            tracks = np.asarray(data["track"])
            gates = np.asarray(data["gate"])
            depths = np.asarray(data["depth"]) / ultrasound.rail_bottom_depth
            for track in (0, 1):
                for row, gate in enumerate(gate_ids):
                    mask = ((tracks == track) & (gates == gate) & (bins >= start) & (bins < stop)
                            & (x >= lower) & (x < upper)
                            & (depths >= min_depth[row]) & (depths <= max_depth[row]))
                    active, inverse, counts = np.unique(bins[mask], return_inverse=True, return_counts=True)
                    if active.size:
                        top = np.full(active.size, np.inf)
                        bottom = np.full(active.size, -np.inf)
                        np.minimum.at(top, inverse, depths[mask])
                        np.maximum.at(bottom, inverse, depths[mask])
                        pieces[track, int(gate)].append((active, counts, top, bottom))
        progress(f"正在扫描超声回波 {(stop - first) / (last - first):.0%}")

    return {
        key: tuple(np.concatenate(column) for column in zip(*blocks)) if blocks
        else (np.empty(0, dtype=np.int64),) * 4
        for key, blocks in pieces.items()
    }


def _evidence(by_gate, track, gates, low, high):
    found = []
    total = 0
    depth_top, depth_bottom = np.inf, -np.inf
    for gate in gates:
        bins, counts, top, bottom = by_gate[track, gate]
        start, stop = bins.searchsorted([low, high])
        if start < stop:
            found.append(gate)
            total += int(counts[start:stop].sum())
            depth_top = min(depth_top, float(top[start:stop].min()))
            depth_bottom = max(depth_bottom, float(bottom[start:stop].max()))
    return EchoEvidence(found, total, depth_top, depth_bottom)


def _merge_gates(by_gate, track, gates):
    return np.unique(np.concatenate([by_gate[track, gate][0] for gate in gates]))


def _welds(by_gate, track, direct, skew, foot, loss, check_stop):
    skew_bins = _merge_gates(by_gate, track, skew)
    direct_bins = _merge_gates(by_gate, track, direct)
    for run in _runs(np.union1d(skew_bins, direct_bins), 2):
        check_stop()
        start, end = int(run[0]), int(run[-1]) + 1
        if end - start > WELD_WIDTH_BINS:
            continue
        skew_echoes = _evidence(by_gate, track, skew, start, end)
        direct_echoes = _evidence(by_gate, track, direct, start, end)
        wide = (start - WELD_SUPPORT_BINS, end + WELD_SUPPORT_BINS)
        foot_echoes = _evidence(by_gate, track, foot, *wide)
        width = wide[1] - wide[0]
        before = _evidence(by_gate, track, foot, wide[0] - width, wide[0])
        after = _evidence(by_gate, track, foot, wide[1], wide[1] + width)
        local_foot = foot_echoes.count > before.count + after.count
        loss_echoes = _evidence(by_gate, track, loss, *wide)
        opposite = _evidence(by_gate, 1 - track, skew, start - 4, end + 4)
        if skew_echoes.count and (skew_echoes.count >= 3 or local_foot or opposite.count >= 2
                                  or (opposite.count and foot_echoes.count)):
            reason = f"轨头下颚偏斜70°局部回波 {skew_echoes.count} 条"
            if opposite.count:
                reason += "，另一股附近也有偏斜70°回波"
        elif direct_echoes.count >= 3 and len(direct_echoes.gates) == 1 and local_foot and not loss_echoes.count:
            # Flash welds may appear on only one straight 70° channel.
            reason = "局部单通道直70°回波与轨底45°反射邻近"
        else:
            continue
        score = (0.4 + 0.2 * bool(skew_echoes.count) + 0.2 * local_foot
                 + 0.1 * bool(loss_echoes.count) + 0.1 * bool(opposite.count))
        head = _evidence(by_gate, track, direct + skew, start, end)
        yield Candidate(start, end, score, head, NO_ECHOES, foot_echoes, loss_echoes, reason)


def _cracks(by_gate, track, direct, loss, check_stop):
    loss_bins = _merge_gates(by_gate, track, loss)
    heads_near_loss = []
    for gate in direct:
        head = by_gate[track, gate][0]
        heads_near_loss.append(head.searchsorted(loss_bins - CRACK_NEAR_BINS)
                               < head.searchsorted(loss_bins + CRACK_NEAR_BINS, side="right"))
    a, b, c, d, e, f = heads_near_loss
    near_pair = (b & (a | c)) | (e & (d | f))
    for run in _runs(loss_bins[near_pair], 3):
        check_stop()
        if len(run) < 2:
            continue
        start, end = int(run[0]), int(run[-1]) + 1
        head = _evidence(by_gate, track, direct, start - CRACK_NEAR_BINS, end + CRACK_NEAR_BINS)
        loss_echoes = _evidence(by_gate, track, loss, start, end)
        overlap = len(run) / (end - start)
        reason = f"同股相邻直70°通道与0°底波丢失重叠，覆盖率 {overlap:.0%}"
        yield Candidate(start, end, 0.45 + 0.4 * overlap + 0.15 * len(head.gates) / 6,
                        head, NO_ECHOES, NO_ECHOES, loss_echoes, reason)


def _rail_holes(by_gate, track, waist, check_stop):
    for run in _runs(_merge_gates(by_gate, track, waist), 2):
        check_stop()
        start, end = int(run[0]), int(run[-1]) + 1
        if end - start > 15:
            continue
        echoes = _evidence(by_gate, track, waist, start, end)
        if echoes.count < 3 and len(echoes.gates) < 2:
            continue
        score = 0.4 + 0.15 * min(3, len(echoes.gates)) + 0.1 * (len(run) > 1)
        yield Candidate(start, end, score, NO_ECHOES, echoes, NO_ECHOES, NO_ECHOES,
                        f"轨腰局部回波 {echoes.count} 条，深度位于轨头与轨底的内侧参考线之间")


def _joints(by_gate, track, direct, skew, waist, loss, holes, check_stop):
    hole_centers = np.array([(hole.start + hole.end) / 2 for hole in holes])
    for run in _runs(_merge_gates(by_gate, track, direct), 2):
        check_stop()
        start, end = int(run[0]), int(run[-1]) + 1
        if end - start > 20:
            continue
        heads = _evidence(by_gate, track, direct, start, end)
        if len(heads.gates) < 4:
            continue
        center = (start + end) / 2
        first, middle, last = hole_centers.searchsorted([center - JOINT_RADIUS_BINS, center,
                                                       center + JOINT_RADIUS_BINS])
        if middle - first < 2 or last - middle < 2:
            continue
        left = center - hole_centers[first:middle]
        right = hole_centers[middle:last] - center
        paired_holes = np.count_nonzero((np.abs(left[:, None] - right) <= 8).any(axis=1))
        if paired_holes < 2:
            continue
        loss_echoes = _evidence(by_gate, track, loss, start - 5, end + 5)
        if not loss_echoes.count:
            continue
        low, high = min(start, holes[first].start), max(end, holes[last - 1].end)
        head = _evidence(by_gate, track, direct + skew, start, end)
        waist_echoes = _evidence(by_gate, track, waist, low, high)
        yield Candidate(low, high, min(1.0, 0.55 + 0.1 * paired_holes + 0.03 * len(head.gates)),
                        head, waist_echoes, NO_ECHOES, loss_echoes,
                        f"轨头多通道回波与底波丢失邻近，轴线两侧有成组孔波（{paired_holes} 组位置对应）")


def scan_ultrasound_features(
    ultrasound: UltrasoundDataset, dataset: str, output_path: Path, *,
    replay_range: tuple[float, float] | None, ultrasound_offset: float,
    stop_requested: Callable[[], bool], progress: Callable[[str], None],
) -> None:
    def check_stop() -> None:
        if stop_requested():
            raise DataLoadCancelled()

    check_stop()
    source = "dat" if ultrasound.manifest.get("sourceFormat") == "dat" else "cache"
    direct, skew, foot, loss, waist = GATES[source]
    us_low, us_high = (x + ultrasound_offset for x in ultrasound.relative_range())
    lower, upper = sorted(replay_range or (us_low, us_high))
    lower, upper = max(lower, us_low), min(upper, us_high)
    if lower >= upper:
        raise ValueError("所选范围没有可扫描的超声数据")
    by_gate = _gate_bins(ultrasound, lower, upper, ultrasound_offset, GATES[source], check_stop, progress)
    progress("正在整理焊缝、斜裂纹、接头和轨道孔候选…")
    results = []
    for track in (0, 1):
        holes = list(_rail_holes(by_gate, track, waist, check_stop))
        joints = sorted(_joints(by_gate, track, direct, skew, waist, loss, holes, check_stop),
                        key=lambda joint: joint.start)
        groups = (
            ("ultrasound_weld", _welds(by_gate, track, direct, skew, foot, loss, check_stop)),
            ("suspected_oblique_crack", _cracks(by_gate, track, direct, loss, check_stop)),
            ("rail_joint", joints),
            ("rail_hole", holes),
        )
        joint_starts = [joint.start for joint in joints]
        for feature, candidates in groups:
            for hit in candidates:
                check_stop()
                if feature in {"ultrasound_weld", "suspected_oblique_crack"}:
                    # Keep the structural joint and its holes instead of also
                    # labelling its dense track-end echoes as cracks or welds.
                    index = bisect_left(joint_starts, hit.end)
                    if index and joints[index - 1].end > hit.start:
                        continue
                regions = (hit.head, hit.waist, hit.loss) if feature != "ultrasound_weld" else (hit.head,)
                depth_top = min(region.depth_top for region in regions)
                depth_bottom = min(1.0, max(region.depth_bottom for region in regions))
                results.append(dict(
                    event_id=f"US-{feature}-{track}-{hit.start}-{hit.end}", method=ULTRASOUND_SCAN_METHOD,
                    feature=feature, us_track=track, us_source_format=source, us_offset_m=ultrasound_offset,
                    x_start_m=max(lower, hit.start * BIN_M), x_end_m=min(upper, hit.end * BIN_M),
                    depth_top_fraction=round(depth_top, 4), depth_bottom_fraction=round(depth_bottom, 4),
                    peak_anomaly_score=round(hit.score, 4), head_gates="/".join(map(str, hit.head.gates)),
                    waist_gates="/".join(map(str, hit.waist.gates)), foot_gates="/".join(map(str, hit.foot.gates)),
                    loss_gates="/".join(map(str, hit.loss.gates)), candidate_reason=hit.reason,
                ))
    results.sort(key=lambda row: (row["x_start_m"], row["us_track"]))
    write_scan_results(output_path, FIELDS, results, dataset, check_stop)
