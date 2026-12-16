"""Scan the loaded replay DAT segments for local weld and vibration candidates."""

from __future__ import annotations

from math import ceil, floor
from random import Random
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from model_result_store import write_scan_results
from server import DataLoadCancelled, MFLDataset, MFLSegment


STEP_M = 0.1
MAX_SOURCE_GAP_M = 0.01
ENERGY_FLOOR = 1e-12
VOTE_THRESHOLD = 5
WELD_HIGH_MIN = 10
VIBRATION_LOW_MIN = 10
VIBRATION_HIGH_MIN = 0.5
VIBRATION_HIGH_MAX = 2
WEAK_LOW_MIN = 8
WEAK_HIGH_MAX = 4
PROMOTION_DISTANCE_M = 0.3
CHANNEL_NAMES = tuple(
    f"{rail}{axis}channel{number}"
    for rail in ("left", "right")
    for axis in ("x", "z")
    for number in range(1, 9)
)
RULES = (
    ("weld", "焊缝", 1.589),
    ("vibration_interference", "振动干扰", 1.314),
)
CSV_FIELDS = (
    "event_id", "mfl_segment", "rail", "start_record", "end_record",
    "peak_anomaly_score", "dataset", "format_version", "model_name",
    "method", "frequency_hint", "frequency_hint_name", "x_start_m", "x_end_m",
    "center_m", "window_m", "candidate_windows", "votes_x", "votes_z",
    "low_ratio_x", "low_ratio_z", "high_ratio_x", "high_ratio_z",
    "cross_side_promoted", "candidate_reason",
)


def _continuous_spans(
    index: np.ndarray,
    spacing: float,
    stop: Callable[[], None],
) -> Iterator[tuple[int, int]]:
    span_start = 0
    for first in range(0, len(index) - 1, 1_000_000):
        stop()
        steps = np.diff(index[first:first + 1_000_001].astype(np.int64))
        if (steps < 0).any():
            raise ValueError("原始 DAT index 存在回退")
        for gap in np.flatnonzero(steps * spacing > MAX_SOURCE_GAP_M + 1e-12):
            next_start = first + int(gap) + 1
            yield span_start, next_start
            span_start = next_start
    yield span_start, len(index)


def _window_metrics(
    segment: MFLSegment,
    index: np.ndarray,
    centers: np.ndarray,
    origin: float,
    spacing: float,
    span: tuple[int, int],
    samples: int,
    stop: Callable[[], None],
    advance: Callable[[float], None],
    vibration: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    width = samples * spacing
    time_axis = np.linspace(-1, 1, samples)
    trend_norm = (time_axis ** 2).sum()
    hann = np.hanning(samples)
    normalization = samples * (hann ** 2).sum()
    frequencies = np.fft.rfftfreq(samples, spacing)
    bands = (slice(1, np.searchsorted(frequencies, 5)),
             slice(np.searchsorted(frequencies, 20), np.searchsorted(frequencies, 50)))
    offsets = np.arange(samples) * spacing
    medians = np.empty((len(centers), 2, 2, 2))
    votes = np.empty((len(centers), 2, 2), dtype=np.uint8)
    weak_votes = np.empty_like(votes) if vibration else None

    for first in range(0, len(centers), 48):
        stop()
        batch_centers = centers[first:first + 48]
        # Pad the lookup to keep duplicate-record averaging complete at both
        # ends of the actual interpolation grid.
        low = batch_centers[0] - 1.5 * width - 2 * spacing
        high = batch_centers[-1] + 1.5 * width + 2 * spacing
        # A ceiling preserves searchsorted(left) on integer raw indices and
        # avoids promoting the entire DAT index array on every scalar lookup.
        start = max(span[0], int(index.searchsorted(ceil(origin + low / spacing))) - 1)
        last = min(span[1] - 1, int(index.searchsorted(ceil(origin + high / spacing))))
        start = int(index.searchsorted(index[start], "left"))
        end = int(index.searchsorted(index[last], "right"))
        reference = index[start:end]
        raw, inverse, counts = np.unique(reference, return_inverse=True, return_counts=True)
        positions = (raw.astype(float) - origin) * spacing
        means = []
        for name in CHANNEL_NAMES:
            records = segment.channels[name][start:end]
            if not np.array_equal(records["index"], reference):
                raise ValueError(f"{name}.dat 的 index 与 leftxchannel1.dat 不一致")
            values = np.asarray(records["value"], dtype=float) / 1000.0
            means.append(np.bincount(inverse, weights=values) / counts)

        energies = []
        # Use the same spatial grid and one-sided periodogram as the trial.
        for shift in (0.0, -width, width):
            grid = (batch_centers[:, None] + shift - width / 2 + offsets).ravel()
            values = np.stack([
                np.interp(grid, positions, channel, left=np.nan, right=np.nan)
                .reshape(len(batch_centers), samples)
                for channel in means
            ], axis=1)
            values -= values.mean(axis=-1, keepdims=True)
            slopes = (values * time_axis).sum(axis=-1, keepdims=True) / trend_norm
            values -= slopes * time_axis
            power = np.abs(np.fft.rfft(values * hann, axis=-1)) ** 2 / normalization
            power[..., 1:-1 if samples % 2 == 0 else None] *= 2
            energies.append(np.stack([power[..., band].sum(axis=-1) for band in bands], axis=-1))

        target, before, after = energies
        background = (before + after) / 2
        batch = slice(first, first + len(batch_centers))
        ratios = (target / np.maximum(background, ENERGY_FLOOR)).reshape(-1, 2, 2, 8, 2)
        valid = ((background > ENERGY_FLOOR).all(axis=-1)
                 & np.isfinite(target).all(axis=-1)).reshape(-1, 2, 2, 8)
        low_ratio, high_ratio = ratios[..., 0], ratios[..., 1]
        if weak_votes is not None:
            strong = ((low_ratio >= VIBRATION_LOW_MIN) & (high_ratio >= VIBRATION_HIGH_MIN)
                      & (high_ratio <= VIBRATION_HIGH_MAX))
            weak = ((low_ratio >= WEAK_LOW_MIN) & (high_ratio >= VIBRATION_HIGH_MIN)
                    & (high_ratio <= WEAK_HIGH_MAX))
            weak_votes[batch] = (valid & weak).sum(axis=-1)
        else:
            strong = high_ratio >= WELD_HIGH_MIN
        votes[batch] = (valid & strong).sum(axis=-1)
        medians[batch] = np.median(ratios, axis=3)
        advance(float(batch_centers[-1]))
    return medians, votes, weak_votes


def _event_groups(hits: np.ndarray, centers: np.ndarray, width: float) -> list[list[int]]:
    indices = np.flatnonzero(hits)
    boundaries = np.flatnonzero(np.diff(centers[indices]) > STEP_M * 2.01 + 1e-8) + 1
    groups = []
    for run in np.split(indices, boundaries):
        if len(run) < 2:
            continue
        if groups and centers[run[0]] - centers[groups[-1][-1]] <= width + 1e-8:
            groups[-1].extend(run)
        else:
            groups.append(list(run))
    return groups


def _scan_span(
    mfl: MFLDataset,
    segment: MFLSegment,
    index: np.ndarray,
    span: tuple[int, int],
    origin: float,
    scan_bounds: tuple[float, float],
    stop: Callable[[], None],
    progress: Callable[[str, float], None],
) -> Iterator[dict]:
    spacing = mfl.scale_m_per_unit
    span_low = (int(index[span[0]]) - origin) * spacing
    span_high = (int(index[span[1] - 1]) - origin) * spacing
    weld_supports: list[list[tuple[float, float]]] = [[], []]

    for hint, hint_name, nominal_width in RULES:
        samples = round(nominal_width / spacing)
        width = samples * spacing
        lower = max(scan_bounds[0], span_low + 1.5 * width)
        upper = min(scan_bounds[1], span_high - 1.5 * width + spacing)
        centers = np.arange(np.ceil((lower - 1e-10) / STEP_M),
                            np.floor((upper + 1e-10) / STEP_M) + 1) * STEP_M
        if len(centers) < 2:
            continue
        vibration = hint == "vibration_interference"
        medians, votes, weak_votes = _window_metrics(
            segment, index, centers, origin, spacing, span, samples, stop,
            lambda position: progress(hint_name, position), vibration,
        )
        hits = (votes >= VOTE_THRESHOLD).any(axis=-1)
        promoted = np.zeros_like(hits)
        if weak_votes is not None:
            for side in range(2):
                opposite = centers[hits[:, 1 - side]]
                nearby = (np.searchsorted(opposite, centers + PROMOTION_DISTANCE_M + 1e-8, "right")
                          > np.searchsorted(opposite, centers - PROMOTION_DISTANCE_M - 1e-8, "left"))
                promoted[:, side] = nearby & ~hits[:, side] & (weak_votes[:, side] >= VOTE_THRESHOLD).any(axis=-1)
            votes[promoted] = weak_votes[promoted]
            hits |= promoted

        scores = medians[..., 0 if vibration else 1].max(axis=-1)
        for side, rail in enumerate(("left", "right")):
            active = hits[:, side].copy()
            if vibration:
                for weld_low, weld_high in weld_supports[side]:
                    active[centers.searchsorted(weld_low):centers.searchsorted(weld_high, "right")] = False
            for group in _event_groups(active, centers, width):
                stop()
                representative = group[int(np.argmax(scores[group, side]))]
                low_m = max(scan_bounds[0], float(centers[group[0]] - width / 2))
                high_m = min(scan_bounds[1], float(centers[group[-1]] + width / 2))
                if not vibration:
                    weld_supports[side].append((low_m, high_m))
                start = int(index.searchsorted(ceil(origin + low_m / spacing)))
                end = int(index.searchsorted(ceil(origin + high_m / spacing))) - 1
                x_start, x_end = sorted(mfl.x_from_global_units([
                    segment.global_start_units + int(index[start]) - segment.first_index,
                    segment.global_start_units + int(index[end]) - segment.first_index,
                ]))
                low_x, high_x = medians[representative, side, 0]
                low_z, high_z = medians[representative, side, 1]
                votes_x, votes_z = votes[representative, side]
                yield {
                    "event_id": f"BAND-{segment.name}-{rail}-{hint}-{start}-{end}",
                    "mfl_segment": segment.name,
                    "rail": rail,
                    "start_record": start,
                    "end_record": end,
                    "peak_anomaly_score": float(scores[representative, side]),
                    "format_version": "RECSV-1",
                    "model_name": "局部空间频带能量比",
                    "method": "spatial_band_energy_ratio",
                    "frequency_hint": hint,
                    "frequency_hint_name": hint_name,
                    "x_start_m": float(x_start),
                    "x_end_m": float(x_end),
                    "center_m": float(centers[representative] * mfl.direction_sign),
                    "window_m": width,
                    "candidate_windows": len(group),
                    "votes_x": int(votes_x),
                    "votes_z": int(votes_z),
                    "low_ratio_x": float(low_x),
                    "low_ratio_z": float(low_z),
                    "high_ratio_x": float(high_x),
                    "high_ratio_z": float(high_z),
                    "cross_side_promoted": bool(promoted[representative, side]),
                    "candidate_reason": f"{hint_name}频带能量候选，X/Z 通道票数 {votes_x}/{votes_z}",
                }


def sample_ranges(
    mfl: MFLDataset, total_m: float, count: int, seed: int,
    stop: Callable[[], None], progress: Callable[[str], None],
) -> list[dict]:
    """Draw equal disjoint intervals inside continuous DAT runs, in replay coordinates."""
    if count < 1 or total_m < 5 * count:
        raise ValueError("每段至少需要 5 m，请增加总里程或减少段数。")
    length = total_m / count
    rng = Random(seed)
    runs = []
    capacity = 0
    for segment in mfl.segments:
        stop()
        progress(f"{segment.name} 正在查找连续漏磁数据…")
        index = segment.channels[CHANNEL_NAMES[0]]["index"]
        for first, end in _continuous_spans(index, mfl.scale_m_per_unit, stop):
            stop()
            lo, hi = sorted(float(mfl.x_from_global_units(
                segment.global_start_units + int(index[i]) - segment.first_index
            )) for i in (first, end - 1))
            if hi - lo < 5:  # target plus the two background windows
                continue
            slots = floor((hi - lo + 1e-8) / length)
            if slots:
                runs.append((segment.name, lo, hi, slots, (first, end)))
                capacity += slots
    if capacity < count:
        raise ValueError(f"连续漏磁数据不足：每段 {length:g} m 最多可抽 {capacity} 段，"
                         "请减少总里程或缩短单段长度。")
    # Sample capacity slots without replacement, then distribute unused
    # length randomly within each selected run (no fixed starting grid).
    slots = iter(sorted(rng.sample(range(capacity), count)))
    selected = next(slots, capacity)
    result = []
    offset = 0
    for name, lo, hi, size, span in runs:
        offset += size
        n = 0
        while selected < offset:
            n += 1
            selected = next(slots, capacity)
        free = max(0.0, hi - lo - n * length)
        for i, gap in enumerate(sorted(rng.random() * free for _ in range(n))):
            start = lo + gap + i * length
            result.append(dict(mfl_segment=name, start_m=start, end_m=start + length,
                               source_span=span))
    result.sort(key=lambda r: r["start_m"])
    for number, row in enumerate(result, 1):
        row["number"] = number
    return result


def scan_candidates(
    mfl: MFLDataset,
    dataset: str,
    output_path: Path,
    *,
    stop_requested: Callable[[], bool],
    progress: Callable[[str], None],
    replay_range: tuple[float, float] | None = None,
    random_sample: tuple[float, int, int] | None = None,
) -> list[dict]:
    """Write a RECSV from the active dataset's raw DAT and replay coordinates."""
    spacing = mfl.scale_m_per_unit
    if not 0 < spacing <= MAX_SOURCE_GAP_M:
        raise ValueError("漏磁空间标尺须在 0～10 mm 之间，才能分析所需空间频带")

    def check_stop() -> None:
        if stop_requested():
            raise DataLoadCancelled()

    samples = sample_ranges(mfl, *random_sample, check_stop, progress) if random_sample else []
    events = []
    scanned = False
    for number, segment in enumerate(mfl.segments, 1):
        check_stop()
        selected = [row for row in samples if row["mfl_segment"] == segment.name]
        if samples and not selected:
            continue
        origin = segment.first_index + (
            mfl.joint_global_units - segment.global_start_units
        )
        bounds = ((segment.first_index - origin) * spacing,
                  (segment.last_index - origin) * spacing)
        if replay_range is not None:
            requested_lo, requested_hi = sorted(x * mfl.direction_sign for x in replay_range)
            bounds = max(bounds[0], requested_lo), min(bounds[1], requested_hi)
        if bounds[0] >= bounds[1]:
            continue
        prefix = f"{segment.name}（{number}/{len(mfl.segments)} 段）"
        progress(f"{prefix} 正在检查 DAT 空间索引…")
        source = segment.channels[CHANNEL_NAMES[0]]["index"]
        index = np.empty(len(source), dtype=source.dtype)
        for first in range(0, len(source), 1_000_000):
            check_stop()
            index[first:first + 1_000_000] = source[first:first + 1_000_000]

        def report(hint_name: str, position: float) -> None:
            nonlocal scanned
            scanned = True
            percent = (position - bounds[0]) / (bounds[1] - bounds[0])
            progress(f"{prefix} {hint_name}扫描 {percent:.0%}，接头相对里程 {position * mfl.direction_sign:,.1f} m")

        try:
            if selected:
                for sample in selected:
                    check_stop()
                    prefix = f"第 {sample['number']}/{len(samples)} 段 · {segment.name}"
                    bounds = tuple(sorted(sample[k] * mfl.direction_sign
                                          for k in ("start_m", "end_m")))
                    for event in _scan_span(mfl, segment, index, sample["source_span"],
                                            origin, bounds, check_stop, report):
                        event["sample_number"] = sample["number"]
                        events.append(event)
            else:
                for span in _continuous_spans(index, spacing, check_stop):
                    events.extend(_scan_span(mfl, segment, index, span, origin, bounds, check_stop, report))
        except ValueError as exc:
            raise ValueError(f"{segment.name}：{exc}") from exc

    check_stop()
    if not scanned:
        raise ValueError("所选范围内连续漏磁数据不足，无法布置目标和背景窗口")
    events.sort(key=lambda row: (row["x_start_m"], row["rail"], row["frequency_hint"]))
    fields = CSV_FIELDS + ("sample_number",) if samples else CSV_FIELDS
    write_scan_results(output_path, fields, events, dataset, check_stop)
    return [{key: value for key, value in row.items() if key != "source_span"}
            for row in samples]
