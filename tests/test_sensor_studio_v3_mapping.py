from __future__ import annotations

import json
import unittest

import numpy as np

from sensor_studio_v3_mapping.app import build_parser
from sensor_studio_v3_mapping.mapping import (
    DEFAULT_CALIBRATION,
    MappingEngine,
    MappingWorker,
    _rotate_from_reference,
    _rotate_to_reference,
    cv2,
)


class MappingParserTests(unittest.TestCase):
    def test_direction_is_selected_by_one_argument(self):
        parser = build_parser()
        self.assertEqual(
            parser.parse_args([]).mapping_direction,
            "off",
        )
        self.assertEqual(
            parser.parse_args(
                ["--mapping-direction", "cis-to-dvs"]
            ).mapping_direction,
            "cis-to-dvs",
        )
        self.assertEqual(
            parser.parse_args(
                ["--mapping-direction", "dvs-to-cis"]
            ).mapping_direction,
            "dvs-to-cis",
        )

    def test_v3_mapping_worker_rejects_off_direction(self):
        with self.assertRaises(ValueError):
            MappingWorker(None, None, direction="off")


class MappingCalibrationTests(unittest.TestCase):
    def test_bundled_calibration_is_the_reviewed_five_pose_result(self):
        calibration = json.loads(
            DEFAULT_CALIBRATION.read_text(encoding="utf-8")
        )
        self.assertEqual(
            calibration["calibration_id"],
            "flash_checkerboard_2026-12-29_five_pose",
        )
        self.assertEqual(calibration["reference_camera"], "dvs_master")
        self.assertEqual(calibration["used_pose_count"], 5)

    def test_rotation_helpers_match_matrix_column_convention(self):
        R = np.array(
            [
                [0.9993, -0.0048, 0.0364],
                [0.0074, 0.9974, -0.0713],
                [-0.0359, 0.0716, 0.9968],
            ]
        )
        points = np.array([[0.2, -0.1, 0.7], [-0.4, 0.3, 1.1]])
        np.testing.assert_allclose(
            _rotate_to_reference(points, R),
            points @ R.T,
            atol=1e-12,
        )
        np.testing.assert_allclose(
            _rotate_from_reference(points, R),
            points @ R,
            atol=1e-12,
        )

    @unittest.skipIf(cv2 is None, "OpenCV is optional for recording-only mode")
    def test_live_engine_geometry_and_blank_frame(self):
        engine = MappingEngine(min_depth_m=0.4, max_depth_m=2.0)
        self.assertAlmostEqual(
            engine.baseline_m,
            0.13684039194010403,
            places=5,
        )
        self.assertGreater(engine.f_rect, 400.0)
        # A blank stereo pair has no texture and therefore no valid depth, but
        # it must still traverse the complete mapping path without exceptions.
        frame = np.zeros((720, 2560, 3), dtype=np.uint8)
        result = engine.process(
            frame,
            dvs_master_bgr=None,
            dvs_slave_bgr=None,
            direction="cis-to-dvs",
        )
        self.assertEqual(result.panels[0].shape, (320, 320, 3))
        self.assertEqual(result.panels[1].shape, (320, 320, 3))
        self.assertEqual(result.depth_preview.shape, (180, 320, 3))
        self.assertEqual(result.stats["depth_valid_pixels"], 0)


if __name__ == "__main__":
    unittest.main()
