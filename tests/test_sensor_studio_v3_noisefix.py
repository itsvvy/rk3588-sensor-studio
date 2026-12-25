from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sensor_studio_v3_noisefix.sources import (
    DEFAULT_BIAS_FILE,
    DEFAULT_HOT_PIXELS_FILE,
    load_hot_pixels,
    parse_bias_file,
    write_bias_file,
)


class NoiseFixConfigTests(unittest.TestCase):
    def test_default_bias_profile(self):
        values = parse_bias_file(DEFAULT_BIAS_FILE)
        self.assertEqual(values["bias_diff"], 51)
        self.assertEqual(values["bias_diff_on"], 35)
        self.assertEqual(values["bias_diff_off"], 35)
        self.assertEqual(values["bias_hpf"], 0)
        self.assertEqual(values["bias_refr"], 82)

    def test_bias_roundtrip(self):
        values = {"bias_fo": 34, "bias_refr": 82, "bias_diff": 51}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.bias"
            write_bias_file(path, values)
            self.assertEqual(parse_bias_file(path), values)

    def test_default_hot_pixels(self):
        cameras = load_hot_pixels(DEFAULT_HOT_PIXELS_FILE)
        self.assertEqual(len(cameras["2629600159"]), 16)
        self.assertEqual(len(cameras["2629600155"]), 16)
        self.assertIn((262, 118), cameras["2629600159"])
        self.assertIn((149, 247), cameras["2629600155"])


if __name__ == "__main__":
    unittest.main()
