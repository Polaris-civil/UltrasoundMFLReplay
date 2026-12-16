"""Validate ultrasound-only scanning and coordinate import using raw DAT."""

import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from model_result_store import ModelResultStore
from server import DataLoadCancelled, UltrasoundDataset
from ultrasound_feature_detector import scan_ultrasound_features


class UltrasoundFeatureDetectorTest(unittest.TestCase):
    def test_dat_candidates_without_mfl(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            raw = path / "samples_S0.dat"
            rows = (
                (49_701, 3001, (1,)),
                (49_981, 3001, (2, 3, 1)), (50_001, 3001, (2, 3, 1)),
                (50_021, 3001, (2, 3, 1)),
                (50_061, 4001, (1,)), (50_081, 4001, (1,)),
                (50_305, 3001, (17,)), (50_311, 4001, (18,)),
                (50_320, 3001, (6,)), (50_330, 4001, (14,)),
                (50_560, 3001, (17, 17, 17)), (50_580, 3001, (17,)),
                (50_901, 4001, (1,)),
                (51_600, 4001, (5, 13, 5)), (51_800, 4001, (5, 13, 5)),
                (52_001, 4001, (2, 3, 4, 10, 11, 12, 1)),
                (52_019, 4001, (2, 3, 4, 10, 11, 12, 1)),
                (52_200, 4001, (5, 13, 13)), (52_400, 4001, (5, 13, 13)),
                (52_701, 3001, (5, 5, 13)),
                (52_901, 3001, (1,)),
            )
            with raw.open("wb") as stream:
                for position, packet, gates in rows:
                    stream.write(struct.pack("<3I", 8 + 20 * len(gates), packet, position))
                    for gate in gates:
                        depth = {1: 200, 5: 90, 6: 204, 13: 108, 14: 204}.get(gate, 35)
                        stream.write(struct.pack("<5I", depth, gate, 0, 1000, 0))
            us = UltrasoundDataset.from_dat(raw, 0.001, 0, 1, 0.84)
            output = path / "candidates.csv"
            options = dict(replay_range=(49.90, 52.94), ultrasound_offset=0.1,
                           stop_requested=lambda: False, progress=lambda _: None)

            scan_ultrasound_features(us, "fixture", output, **options)
            predictions = ModelResultStore(output, None).predictions
            by_feature = {name: [p for p in predictions if p["source_row"]["feature"] == name]
                          for name in ("ultrasound_weld", "suspected_oblique_crack", "rail_joint", "rail_hole")}
            welds = by_feature["ultrasound_weld"]
            self.assertEqual([p["us_track"] for p in welds], [0, 1, 1])
            self.assertTrue(all("焊缝" in p["label_name"] for p in welds))
            self.assertTrue(all(50.38 <= p["x_start_m"] <= 50.70 for p in welds))
            self.assertTrue(all("start_record" not in p for p in welds))
            self.assertTrue(all(p["depth_bottom_fraction"] < 0.2 for p in welds))
            candidates = by_feature["suspected_oblique_crack"]
            self.assertEqual([p["us_track"] for p in candidates], [1])
            self.assertTrue(candidates[0]["x_start_m"] < 50.1 < candidates[0]["x_end_m"])
            joints = by_feature["rail_joint"]
            self.assertEqual([p["us_track"] for p in joints], [0])
            self.assertTrue(joints[0]["x_start_m"] < 52.1 < joints[0]["x_end_m"])
            self.assertEqual(joints[0]["depth_bottom_fraction"], 1)
            holes = by_feature["rail_hole"]
            self.assertEqual(len(holes), 5)
            self.assertTrue(all(0.2 < p["depth_top_fraction"] < p["depth_bottom_fraction"] < 0.87 for p in holes))

            original = output.read_bytes()
            with self.assertRaises(DataLoadCancelled):
                scan_ultrasound_features(us, "fixture", output, **dict(options, stop_requested=lambda: True))
            self.assertEqual(output.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
