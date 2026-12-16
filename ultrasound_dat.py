"""Read RFRP B-scan packets directly from DAT files."""

from __future__ import annotations

import mmap
import re
import struct
import sys
from array import array
from pathlib import Path
from typing import Callable

import numpy as np


DAT_SEGMENT = re.compile(r"_S(\d+)\.dat$", re.IGNORECASE)
HEADER = struct.Struct("<II")
ID = struct.Struct("<I")
ECHO = struct.Struct("<5I")
TRACK_BY_PACKET = {3001: 1, 4001: 0}
RECORD_DTYPE = np.dtype([
    ("id", "<u4"), ("depth", "<u4"), ("gate", "<u4"),
    ("field3", "<u4"), ("field4", "<u4"), ("field5", "<u4"),
])


def dat_files(source: Path) -> list[tuple[Path, int]]:
    paths = source.iterdir() if source.is_dir() else (source,)
    files = [
        (path, int(match[1]))
        for path in paths
        if (match := DAT_SEGMENT.search(path.name)) and path.is_file()
    ]
    files.sort(key=lambda item: (item[1], item[0].name))
    if not files:
        raise FileNotFoundError(f"未找到超声 DAT（*_S数字.dat）：{source}")
    if len({segment for _, segment in files}) != len(files):
        raise ValueError(f"超声 DAT 存在重复段号：{source}")
    return files


def read_dat(
    path: Path, check_cancel: Callable[[], None]
) -> tuple[dict[int, np.ndarray], dict[int, float]]:
    """Decode the 3001/4001 packet families used by the RFRP S0/S1 samples."""
    rows = {track: array("I") for track in TRACK_BY_PACKET.values()}
    mileage_by_id = {}
    with path.open("rb") as stream:
        if not stream.read(1):
            raise ValueError(f"超声 DAT 为空：{path}")
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            offset = 0
            packet_count = 0
            while offset < len(data):
                if packet_count % 8192 == 0:
                    check_cancel()
                if len(data) - offset < HEADER.size:
                    raise ValueError(f"{path.name}: DAT 包头不完整，偏移 {offset:#x}")
                length, packet_type = HEADER.unpack_from(data, offset)
                end = offset + length + 4
                if length < 4 or end > len(data):
                    raise ValueError(f"{path.name}: DAT 包长度无效，偏移 {offset:#x}")
                if packet_type in TRACK_BY_PACKET:
                    if length < 8 or (length - 8) % ECHO.size:
                        raise ValueError(f"{path.name}: DAT 回波包长度无效，偏移 {offset:#x}")
                    ident, = ID.unpack_from(data, offset + HEADER.size)
                    output = rows[TRACK_BY_PACKET[packet_type]]
                    for address in range(offset + 12, end, ECHO.size):
                        echo = ECHO.unpack_from(data, address)
                        if echo[1] < 29:
                            output.extend((ident, *echo))
                elif packet_type == 2000 and length >= 16:
                    ident, _, mileage_m = struct.unpack_from("<Iff", data, offset + 8)
                    if np.isfinite(mileage_m):
                        mileage_by_id[ident] = mileage_m
                offset = end
                packet_count += 1
    if sys.byteorder != "little":
        for values in rows.values():
            values.byteswap()
    echoes_by_track = {
        track: np.frombuffer(values, dtype=RECORD_DTYPE)
        for track, values in rows.items()
    }
    return echoes_by_track, mileage_by_id
