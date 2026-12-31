from __future__ import annotations

import json
import unittest

import numpy as np

from sensor_studio_v3_mapping.app import build_parser
from sensor_studio_v3_mapping.mapping import (
    DEFAULT_CALIBRATION,
    MappingResult,
    MappingEngine,
    MappingSnapshot,
    MappingWorker,
    _rotate_from_reference,
    _rotate_to_reference,
    cv2,
)
from sensor_studio_v3_mapping.ui import MappingStudioWindow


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
        # A blank frame still produces dense same-side remap images; only
        # pixels outside the CIS/CIS field-of-view overlap stay black.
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
        self.assertEqual(
            result.stats["geometry"], "dense_plane_homography"
        )
        self.assertTrue(result.stats["depth_used"])
        self.assertFalse(result.stats["per_pixel_depth_used"])
        self.assertEqual(result.stats["plane_depth_m"], 0.55)
        self.assertGreater(result.stats["dvs_master_coverage_percent"], 75.0)
        self.assertGreater(result.stats["dvs_slave_coverage_percent"], 75.0)

    @unittest.skipIf(cv2 is None, "OpenCV is optional for recording-only mode")
    def test_fast_cis_to_dvs_path_does_not_build_a_matcher(self):
        engine = MappingEngine(enable_depth=False)
        self.assertFalse(engine.enable_depth)
        self.assertFalse(hasattr(engine, "matcher"))
        frame = np.zeros((720, 2560, 3), dtype=np.uint8)
        result = engine.process(
            frame,
            dvs_master_bgr=None,
            dvs_slave_bgr=None,
            direction="cis-to-dvs",
        )
        self.assertEqual(result.panels[0].shape, (320, 320, 3))

    @unittest.skipIf(cv2 is None, "OpenCV is optional for recording-only mode")
    def test_same_side_vertical_baseline_is_compensated(self):
        far = MappingEngine(enable_depth=False, plane_depth_m=None)
        near = MappingEngine(enable_depth=False, plane_depth_m=0.55)
        for target in ("dvs_master", "dvs_slave"):
            far_x, far_y, _ = far.dense_remaps[target]
            near_x, near_y, _ = near.dense_remaps[target]
            # CIS optical centres are ~22 mm below their paired DVS in the
            # camera y-down frame. Full translation therefore samples CIS from
            # a smaller (higher) source row and moves the rendered CIS content
            # downward onto the native DVS grid.
            self.assertLess(near_y[160, 160], far_y[160, 160] - 20.0)
            self.assertAlmostEqual(
                float(near_x[160, 160]),
                float(far_x[160, 160]),
                delta=5.0,
            )

    @unittest.skipIf(cv2 is None, "OpenCV is optional for recording-only mode")
    def test_cis_to_dvs_uses_dsec_detection_event_colours(self):
        base = np.full((320, 320, 3), 80, dtype=np.uint8)
        event = np.zeros((320, 320, 3), dtype=np.uint8)
        event[:] = (30, 37, 52)
        event[10, 11] = (255, 255, 255)  # positive / ON
        event[20, 21] = (200, 126, 64)  # negative / OFF
        overlaid, positive, negative = MappingEngine._polarity_overlay(
            base, event
        )
        self.assertEqual((positive, negative), (1, 1))
        np.testing.assert_array_equal(overlaid[10, 11], [255, 0, 0])
        np.testing.assert_array_equal(overlaid[20, 21], [0, 0, 255])
        np.testing.assert_array_equal(overlaid[0, 0], [80, 80, 80])

    def test_mapping_window_content_is_only_the_native_picture(self):
        view = MappingStudioWindow.__new__(MappingStudioWindow)
        view.mapper = type("Mapper", (), {"direction": "cis-to-dvs"})()
        master = np.zeros((320, 320, 3), dtype=np.uint8)
        slave = np.full((320, 320, 3), 255, dtype=np.uint8)
        result = MappingResult(
            direction="cis-to-dvs",
            panels=(master, slave),
            depth_preview=np.zeros((180, 320, 3), dtype=np.uint8),
        )
        picture = view._render_mapping_canvas(
            MappingSnapshot(sequence=1, result=result)
        )
        self.assertEqual(picture.shape, (480, 960, 3))
        # Display upscaling is visual only; the two native panels remain the
        # source. Left side comes from the black master panel and right side
        # from the white slave panel.
        self.assertLess(int(picture[:, :470].mean()), 2)
        self.assertGreater(int(picture[:, 490:].mean()), 253)


if __name__ == "__main__":
    unittest.main()
