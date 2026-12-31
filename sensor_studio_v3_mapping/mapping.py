from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np


log = logging.getLogger(__name__)

MAPPING_DIRECTIONS = ("off", "cis-to-dvs", "dvs-to-cis")
ENABLED_MAPPING_DIRECTIONS = ("cis-to-dvs", "dvs-to-cis")
DEFAULT_CALIBRATION = (
    Path(__file__).resolve().parent / "calibration" / "four_camera_joint.json"
)

try:
    import cv2
except Exception:  # pragma: no cover - exercised on the target without cv2
    cv2 = None


class MappingUnavailable(RuntimeError):
    """Raised when the optional live-mapping runtime is unavailable."""


@dataclass
class MappingResult:
    direction: str
    panels: tuple[np.ndarray, np.ndarray]
    depth_preview: np.ndarray
    stats: dict[str, Any] = field(default_factory=dict)


@dataclass
class MappingSnapshot:
    sequence: int
    result: MappingResult | None = None
    error: str | None = None
    processing_ms: float = 0.0
    processing_fps: float = 0.0


def _matrix_conf(conf: list[float]) -> np.ndarray:
    fx, fy, cx, cy = conf
    return np.array(
        [[fx, 0.0, cx], [0.0, fy, cy], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def _distortion(values: list[float]) -> np.ndarray:
    return np.asarray(values, dtype=np.float64).reshape(-1)


def _rotate_to_reference(points: np.ndarray, R: np.ndarray) -> np.ndarray:
    """Row-vector form of ``R @ point`` without platform BLAS quirks."""

    return (
        points[:, 0:1] * R[:, 0]
        + points[:, 1:2] * R[:, 1]
        + points[:, 2:3] * R[:, 2]
    )


def _rotate_from_reference(points: np.ndarray, R: np.ndarray) -> np.ndarray:
    """Row-vector form of ``R.T @ point`` without platform BLAS quirks."""

    return (
        points[:, 0:1] * R[0, :]
        + points[:, 1:2] * R[1, :]
        + points[:, 2:3] * R[2, :]
    )


class MappingEngine:
    """Live CIS-stereo depth and depth-aware DVS/CIS reprojection.

    Geometry follows the accepted five-pose four-camera calibration:
    ``X_dvs_master = R_ref_from_camera @ X_camera + t_ref_from_camera``.
    Left- and right-referenced CIS stereo depths are computed on a 640x360
    rectified grid. Left CIS projects to DVS master and right CIS projects to
    DVS slave; no second DVS-stereo depth map is required.
    """

    RECT_WIDTH = 640
    RECT_HEIGHT = 360
    DVS_SIZE = 320

    def __init__(
        self,
        calibration_path: Path | str = DEFAULT_CALIBRATION,
        *,
        min_depth_m: float = 0.35,
        max_depth_m: float = 5.0,
        enable_depth: bool = True,
        plane_depth_m: float | None = 0.55,
    ) -> None:
        if cv2 is None:
            raise MappingUnavailable(
                "实时 mapping 需要 OpenCV（python3-opencv 或 opencv-python）"
            )
        self.calibration_path = Path(calibration_path)
        self.raw_calibration = json.loads(
            self.calibration_path.read_text(encoding="utf-8")
        )
        if self.raw_calibration.get("reference_camera") != "dvs_master":
            raise ValueError("mapping 标定参考相机必须为 dvs_master")
        self.min_depth_m = float(min_depth_m)
        self.max_depth_m = float(max_depth_m)
        self.enable_depth = bool(enable_depth)
        self.plane_depth_m = (
            None if plane_depth_m is None else float(plane_depth_m)
        )
        if self.plane_depth_m is not None and self.plane_depth_m < 0.05:
            raise ValueError("稠密映射工作距离必须 >= 0.05 m，或设为 None")
        if not 0.05 <= self.min_depth_m < self.max_depth_m:
            raise ValueError("深度范围不合理")

        cameras = self.raw_calibration["cameras"]
        self.cis_left_K = np.asarray(
            cameras["cis_left"]["camera_matrix"], dtype=np.float64
        )
        self.cis_left_D = _distortion(
            cameras["cis_left"]["distortion_coefficients_k1_k2_p1_p2_k3"]
        )
        self.cis_right_K = np.asarray(
            cameras["cis_right"]["camera_matrix"], dtype=np.float64
        )
        self.cis_right_D = _distortion(
            cameras["cis_right"]["distortion_coefficients_k1_k2_p1_p2_k3"]
        )

        self.R_ref_from_camera: dict[str, np.ndarray] = {}
        self.t_ref_from_camera: dict[str, np.ndarray] = {}
        self.target_K: dict[str, np.ndarray] = {}
        self.target_D: dict[str, np.ndarray] = {}
        for name, camera in cameras.items():
            transform = camera["T_reference_from_camera"]
            self.R_ref_from_camera[name] = np.asarray(
                transform["R"], dtype=np.float64
            )
            self.t_ref_from_camera[name] = np.asarray(
                transform["t_m"], dtype=np.float64
            )
            self.target_K[name] = np.asarray(
                camera["camera_matrix"], dtype=np.float64
            )
            self.target_D[name] = _distortion(
                camera["distortion_coefficients_k1_k2_p1_p2_k3"]
            )

        self._init_dvs_rays()
        self._init_dense_maps()
        if self.enable_depth:
            self._init_cis_rectification()
            self._init_stereo_matcher()

    def _init_cis_rectification(self) -> None:
        # OpenCV convention: X_right = R_right_from_left @ X_left + T_m.
        R_left = self.R_ref_from_camera["cis_left"]
        R_right = self.R_ref_from_camera["cis_right"]
        t_left = self.t_ref_from_camera["cis_left"]
        t_right = self.t_ref_from_camera["cis_right"]
        R_right_from_left = R_right.T @ R_left
        t_right_from_left = R_right.T @ (t_left - t_right)

        (
            self.R1,
            self.R2,
            P1_full,
            P2_full,
            _Q,
            _roi1,
            _roi2,
        ) = cv2.stereoRectify(
            self.cis_left_K,
            self.cis_left_D,
            self.cis_right_K,
            self.cis_right_D,
            (1280, 720),
            R_right_from_left,
            t_right_from_left.reshape(3, 1),
            flags=0,
            alpha=0,
        )
        scale = self.RECT_WIDTH / 1280.0
        self.P1 = P1_full.copy()
        self.P2 = P2_full.copy()
        self.P1[:2, :] *= scale
        self.P2[:2, :] *= scale
        self.f_rect = float(self.P1[0, 0])
        self.cx_rect = float(self.P1[0, 2])
        self.cy_rect = float(self.P1[1, 2])
        self.f_rect_right = float(self.P2[0, 0])
        self.cx_rect_right = float(self.P2[0, 2])
        self.cy_rect_right = float(self.P2[1, 2])
        self.baseline_m = float(-self.P2[0, 3] / self.f_rect)
        if not self.baseline_m > 0:
            raise ValueError(f"无效 CIS 基线: {self.baseline_m}")

        self.map_left_x, self.map_left_y = cv2.initUndistortRectifyMap(
            self.cis_left_K,
            self.cis_left_D,
            self.R1,
            self.P1,
            (self.RECT_WIDTH, self.RECT_HEIGHT),
            cv2.CV_32FC1,
        )
        self.map_right_x, self.map_right_y = cv2.initUndistortRectifyMap(
            self.cis_right_K,
            self.cis_right_D,
            self.R2,
            self.P2,
            (self.RECT_WIDTH, self.RECT_HEIGHT),
            cv2.CV_32FC1,
        )

        # R1 maps an unrectified left-camera vector to the rectified left
        # camera frame.  Compose that with the calibrated left-camera pose.
        self.R_ref_from_rect_left = self.R_ref_from_camera["cis_left"] @ self.R1.T
        self.t_ref_from_rect_left = self.t_ref_from_camera["cis_left"].copy()
        self.R_ref_from_rect_right = (
            self.R_ref_from_camera["cis_right"] @ self.R2.T
        )
        self.t_ref_from_rect_right = self.t_ref_from_camera["cis_right"].copy()
        self.clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    def _init_dvs_rays(self) -> None:
        grid_x, grid_y = np.meshgrid(
            np.arange(self.DVS_SIZE, dtype=np.float32),
            np.arange(self.DVS_SIZE, dtype=np.float32),
        )
        raw = np.stack((grid_x, grid_y), axis=-1).reshape(-1, 1, 2)
        self.dvs_normalized_rays: dict[str, np.ndarray] = {}
        for name in ("dvs_master", "dvs_slave"):
            normalized = cv2.undistortPoints(
                raw,
                self.target_K[name],
                self.target_D[name],
            ).reshape(self.DVS_SIZE, self.DVS_SIZE, 2)
            self.dvs_normalized_rays[name] = normalized.astype(np.float64)

    def _init_dense_maps(self) -> None:
        """Precompute DSEC-Detection-style dense remaps for same-side pairs.

        When ``plane_depth_m`` is set, each DVS ray intersects a fronto-parallel
        plane at that working distance and the full calibrated ``R,t`` is used.
        This is required because the accepted rig has a ~22 mm vertical
        same-side baseline. ``None`` falls back to the DSEC far-field
        pure-rotation approximation.
        """

        self.dense_remaps: dict[str, tuple[np.ndarray, np.ndarray, float]] = {}
        pairs = {
            "dvs_master": "cis_left",
            "dvs_slave": "cis_right",
        }
        for target, source in pairs.items():
            rays_dvs = self.dvs_normalized_rays[target].reshape(-1, 2)
            points_dvs = np.column_stack(
                (rays_dvs, np.ones(len(rays_dvs), dtype=np.float64))
            )
            if self.plane_depth_m is None:
                # Far-field DSEC approximation: directions only, no translation.
                points_ref = _rotate_to_reference(
                    points_dvs, self.R_ref_from_camera[target]
                )
                points_cis = _rotate_from_reference(
                    points_ref, self.R_ref_from_camera[source]
                )
            else:
                # Inverse plane homography for the dense remap: intersect each
                # target DVS ray with Z_target = working distance, then use the
                # complete same-side R,t to find the source CIS pixel.
                points_target = points_dvs * self.plane_depth_m
                points_ref = (
                    _rotate_to_reference(
                        points_target, self.R_ref_from_camera[target]
                    )
                    + self.t_ref_from_camera[target]
                )
                points_cis = _rotate_from_reference(
                    points_ref - self.t_ref_from_camera[source],
                    self.R_ref_from_camera[source],
                )
            u, v = self._project_points(
                points_cis,
                self.target_K[source],
                self.target_D[source],
            )
            # Both accepted CIS cameras are 1280x720; use explicit image sizes
            # from the calibration-independent hardware contract.
            source_w, source_h = 1280, 720
            valid = (
                (points_cis[:, 2] > 1e-6)
                & np.isfinite(u)
                & np.isfinite(v)
                & (u >= 0.0)
                & (u <= source_w - 1.0)
                & (v >= 0.0)
                & (v <= source_h - 1.0)
            )
            map_x = np.where(valid, u, -1.0).reshape(
                self.DVS_SIZE, self.DVS_SIZE
            ).astype(np.float32)
            map_y = np.where(valid, v, -1.0).reshape(
                self.DVS_SIZE, self.DVS_SIZE
            ).astype(np.float32)
            self.dense_remaps[target] = (
                map_x,
                map_y,
                float(valid.mean() * 100.0),
            )

    def _init_stereo_matcher(self) -> None:
        max_disparity_at_min_depth = (
            self.f_rect * self.baseline_m / self.min_depth_m
        )
        num_disparities = int(
            math.ceil(max_disparity_at_min_depth / 16.0) * 16
        )
        num_disparities = max(64, min(256, num_disparities))
        self.num_disparities = num_disparities
        block_size = 7
        channels = 1
        self.matcher = cv2.StereoSGBM_create(
            minDisparity=0,
            numDisparities=num_disparities,
            blockSize=block_size,
            P1=8 * channels * block_size * block_size,
            P2=32 * channels * block_size * block_size,
            disp12MaxDiff=1,
            preFilterCap=31,
            uniquenessRatio=15,
            speckleWindowSize=150,
            speckleRange=2,
            # HH + a 7x7 window gave a much cleaner diagnostic depth map on
            # the reviewed flashing-board sample than the faster 3-way mode.
            mode=cv2.STEREO_SGBM_MODE_HH,
        )

    @staticmethod
    def _project_points(
        points: np.ndarray,
        K: np.ndarray,
        D: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        z = points[:, 2]
        safe_z = np.where(np.abs(z) > 1e-12, z, np.nan)
        x = points[:, 0] / safe_z
        y = points[:, 1] / safe_z
        r2 = x * x + y * y
        distortion = np.zeros(5, dtype=np.float64)
        distortion[: min(5, len(D))] = D[:5]
        k1, k2, p1, p2, k3 = distortion
        radial = 1.0 + k1 * r2 + k2 * r2 * r2 + k3 * r2 * r2 * r2
        xy = x * y
        x_distorted = (
            x * radial + 2.0 * p1 * xy + p2 * (r2 + 2.0 * x * x)
        )
        y_distorted = (
            y * radial + p1 * (r2 + 2.0 * y * y) + 2.0 * p2 * xy
        )
        u = K[0, 0] * x_distorted + K[0, 1] * y_distorted + K[0, 2]
        v = K[1, 1] * y_distorted + K[1, 2]
        return u, v

    def _depth_from_cis_stereo(
        self,
        cis_left_bgr: np.ndarray,
        cis_right_bgr: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        rect_left = cv2.remap(
            cis_left_bgr,
            self.map_left_x,
            self.map_left_y,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )
        rect_right = cv2.remap(
            cis_right_bgr,
            self.map_right_x,
            self.map_right_y,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )
        # The reviewed flashing-checkerboard route uses the green channel to
        # avoid magenta overexposure in the standard RGB colour channels.
        gray_left = self.clahe.apply(rect_left[:, :, 1])
        gray_right = self.clahe.apply(rect_right[:, :, 1])
        disparity_left_fixed = self.matcher.compute(gray_left, gray_right)
        # A right-referenced disparity is needed for the right CIS -> DVS slave
        # view. Matched right-to-left on horizontally flipped rectified rows,
        # then flipped back into the native right-rectified coordinates.
        disparity_right_fixed = cv2.flip(
            self.matcher.compute(
                cv2.flip(gray_right, 1),
                cv2.flip(gray_left, 1),
            ),
            1,
        )

        def to_depth(disparity_fixed: np.ndarray) -> np.ndarray:
            disparity = disparity_fixed.astype(np.float32) / 16.0
            valid_disparity = (
                (disparity_fixed != np.iinfo(disparity_fixed.dtype).min)
                & (disparity > 0.0)
                & (disparity < float(self.num_disparities))
            )
            depth = np.full(disparity.shape, np.nan, dtype=np.float32)
            depth[valid_disparity] = (
                self.f_rect * self.baseline_m / disparity[valid_disparity]
            )
            depth[
                (depth < self.min_depth_m) | (depth > self.max_depth_m)
            ] = np.nan
            return depth

        return (
            to_depth(disparity_left_fixed),
            to_depth(disparity_right_fixed),
            rect_left,
            rect_right,
        )

    def _depth_points_in_reference(
        self,
        depth_rect: np.ndarray,
        rect_image: np.ndarray,
        *,
        side: str,
    ) -> tuple[np.ndarray, np.ndarray]:
        if side == "left":
            fx = self.f_rect
            cx = self.cx_rect
            cy = self.cy_rect
            R_ref_from_rect = self.R_ref_from_rect_left
            t_ref_from_rect = self.t_ref_from_rect_left
        else:
            fx = self.f_rect_right
            cx = self.cx_rect_right
            cy = self.cy_rect_right
            R_ref_from_rect = self.R_ref_from_rect_right
            t_ref_from_rect = self.t_ref_from_rect_right
        ys, xs = np.nonzero(np.isfinite(depth_rect))
        z_rect = depth_rect[ys, xs].astype(np.float64)
        points_rect = np.column_stack(
            (
                (xs.astype(np.float64) - cx)
                * z_rect
                / fx,
                (ys.astype(np.float64) - cy)
                * z_rect
                / fx,
                z_rect,
            )
        )
        points_ref = _rotate_to_reference(
            points_rect, R_ref_from_rect
        ) + t_ref_from_rect
        # DSEC-Detection renders red/blue events directly over the remapped
        # RGB image. Keep the projected CIS colour as the mapping base.
        colors_bgr = rect_image[ys, xs].copy()
        return points_ref, colors_bgr

    def _rasterize_to_dvs(
        self,
        target: str,
        points_ref: np.ndarray,
        colors_bgr: np.ndarray,
    ) -> tuple[np.ndarray, np.ndarray]:
        R_ref = self.R_ref_from_camera[target]
        t_ref = self.t_ref_from_camera[target]
        points_target = _rotate_from_reference(points_ref - t_ref, R_ref)
        z = points_target[:, 2]
        visible_z = z > 1e-6
        u, v = self._project_points(
            points_target,
            self.target_K[target],
            self.target_D[target],
        )
        x = np.rint(u).astype(np.int64)
        y = np.rint(v).astype(np.int64)
        bounds = (
            visible_z
            & np.isfinite(u)
            & np.isfinite(v)
            & (x >= 0)
            & (x < self.DVS_SIZE)
            & (y >= 0)
            & (y < self.DVS_SIZE)
        )
        source_indices = np.flatnonzero(bounds)
        base = np.zeros((self.DVS_SIZE, self.DVS_SIZE, 3), dtype=np.uint8)
        z_buffer = np.full(
            (self.DVS_SIZE, self.DVS_SIZE), np.nan, dtype=np.float32
        )
        if source_indices.size:
            # Draw far points first and near points last, implementing a small
            # nearest-surface z-buffer without requiring a depth library.
            order = np.argsort(z[source_indices])[::-1]
            source_indices = source_indices[order]
            px = x[source_indices]
            py = y[source_indices]
            base[py, px] = colors_bgr[source_indices]
            z_buffer[py, px] = z[source_indices].astype(np.float32)
        return base, z_buffer

    @staticmethod
    def _event_masks(event_bgr: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        if event_bgr is None or event_bgr.shape[:2] != (320, 320):
            empty = np.zeros((320, 320), dtype=bool)
            return empty, empty
        positive = (
            (event_bgr[:, :, 0] == 255)
            & (event_bgr[:, :, 1] == 255)
            & (event_bgr[:, :, 2] == 255)
        )
        negative = (
            (event_bgr[:, :, 0] == 200)
            & (event_bgr[:, :, 1] == 126)
            & (event_bgr[:, :, 2] == 64)
        )
        return positive, negative

    @staticmethod
    def _polarity_overlay(
        base_bgr: np.ndarray,
        event_bgr: np.ndarray | None,
    ) -> tuple[np.ndarray, int, int]:
        positive, negative = MappingEngine._event_masks(event_bgr)
        # DSEC-Detection render_events_on_image convention, directly on RGB:
        # polarity 0 is red [0, 0, 255] in BGR; polarity 1 is blue [255, 0, 0].
        canvas = base_bgr.copy()
        canvas[negative] = (0, 0, 255)
        canvas[positive] = (255, 0, 0)
        return canvas, int(positive.sum()), int(negative.sum())

    @staticmethod
    def _depth_preview(depth_rect: np.ndarray) -> np.ndarray:
        valid = np.isfinite(depth_rect)
        normalized = np.zeros(depth_rect.shape, dtype=np.uint8)
        if np.any(valid):
            values = depth_rect[valid]
            low, high = np.percentile(values, (2, 98))
            if high - low < 0.02:
                low = float(values.min())
                high = float(values.max())
            if high - low < 1e-6:
                high = low + 1e-6
            normalized[valid] = np.clip(
                (values - low) / (high - low) * 255.0,
                0,
                255,
            ).astype(np.uint8)
        color = cv2.applyColorMap(normalized, cv2.COLORMAP_TURBO)
        color[~valid] = (0, 0, 0)
        return cv2.resize(
            color,
            (320, 180),
            interpolation=cv2.INTER_AREA,
        )

    def _project_dvs_events_to_cis_left(
        self,
        target: str,
        event_bgr: np.ndarray | None,
        target_depth: np.ndarray,
        cis_left_bgr: np.ndarray,
    ) -> tuple[np.ndarray, int, int, int]:
        positive, negative = self._event_masks(event_bgr)
        active = (positive | negative) & np.isfinite(target_depth)
        ys, xs = np.nonzero(active)
        gray = cv2.cvtColor(cis_left_bgr, cv2.COLOR_BGR2GRAY)
        dimmed = np.clip(gray.astype(np.float32) * 0.58, 0, 255).astype(
            np.uint8
        )
        canvas = cv2.cvtColor(dimmed, cv2.COLOR_GRAY2BGR)
        mapped_positive = 0
        mapped_negative = 0
        if ys.size:
            rays = self.dvs_normalized_rays[target][ys, xs]
            z = target_depth[ys, xs].astype(np.float64)
            points_target = np.column_stack(
                (
                    rays[:, 0] * z,
                    rays[:, 1] * z,
                    z,
                )
            )
            points_ref = _rotate_to_reference(
                points_target, self.R_ref_from_camera[target]
            ) + self.t_ref_from_camera[target]
            R_left = self.R_ref_from_camera["cis_left"]
            t_left = self.t_ref_from_camera["cis_left"]
            points_left = _rotate_from_reference(points_ref - t_left, R_left)
            u, v = self._project_points(
                points_left,
                self.cis_left_K,
                self.cis_left_D,
            )
            x = np.rint(u).astype(np.int64)
            y = np.rint(v).astype(np.int64)
            in_bounds = (
                (points_left[:, 2] > 1e-6)
                & np.isfinite(u)
                & np.isfinite(v)
                & (x >= 0)
                & (x < 1280)
                & (y >= 0)
                & (y < 720)
            )
            for index in np.flatnonzero(in_bounds):
                color = (
                    (255, 92, 32) if positive[ys[index], xs[index]] else (32, 76, 255)
                )
                cv2.circle(
                    canvas,
                    (int(x[index]), int(y[index])),
                    1,
                    color,
                    -1,
                    cv2.LINE_AA,
                )
                if positive[ys[index], xs[index]]:
                    mapped_positive += 1
                else:
                    mapped_negative += 1
        return (
            canvas,
            mapped_positive,
            mapped_negative,
            int(positive.sum() + negative.sum()),
        )

    def _process_dense_cis_to_dvs(
        self,
        cis_left: np.ndarray,
        cis_right: np.ndarray,
        *,
        dvs_master_bgr: np.ndarray | None,
        dvs_slave_bgr: np.ndarray | None,
    ) -> MappingResult:
        master_x, master_y, master_valid_percent = self.dense_remaps[
            "dvs_master"
        ]
        slave_x, slave_y, slave_valid_percent = self.dense_remaps["dvs_slave"]
        master_base = cv2.remap(
            cis_left,
            master_x,
            master_y,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )
        slave_base = cv2.remap(
            cis_right,
            slave_x,
            slave_y,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )
        master_panel, master_pos, master_neg = self._polarity_overlay(
            master_base, dvs_master_bgr
        )
        slave_panel, slave_pos, slave_neg = self._polarity_overlay(
            slave_base, dvs_slave_bgr
        )
        return MappingResult(
            direction="cis-to-dvs",
            panels=(master_panel, slave_panel),
            depth_preview=np.zeros((180, 320, 3), dtype=np.uint8),
            stats={
                "direction": "cis-to-dvs",
                "geometry": (
                    "dense_plane_homography"
                    if self.plane_depth_m is not None
                    else "dense_rotation_homography"
                ),
                "depth_used": self.plane_depth_m is not None,
                "per_pixel_depth_used": False,
                "plane_depth_m": self.plane_depth_m,
                "dvs_master_source": "cis_left",
                "dvs_slave_source": "cis_right",
                "dvs_master_coverage_percent": master_valid_percent,
                "dvs_slave_coverage_percent": slave_valid_percent,
                "master_positive_pixels": master_pos,
                "master_negative_pixels": master_neg,
                "slave_positive_pixels": slave_pos,
                "slave_negative_pixels": slave_neg,
            },
        )

    def process(
        self,
        cis_frame_bgr: np.ndarray | None,
        *,
        dvs_master_bgr: np.ndarray | None,
        dvs_slave_bgr: np.ndarray | None,
        direction: str,
    ) -> MappingResult:
        if direction not in ENABLED_MAPPING_DIRECTIONS:
            raise ValueError(f"unsupported direction: {direction}")
        if cis_frame_bgr is None:
            raise ValueError("尚未收到 CIS 帧")
        if cis_frame_bgr.shape != (720, 2560, 3):
            raise ValueError(f"CIS 图像尺寸异常: {cis_frame_bgr.shape}")
        cis_left = cis_frame_bgr[:, :1280]
        cis_right = cis_frame_bgr[:, 1280:]
        if direction == "cis-to-dvs":
            return self._process_dense_cis_to_dvs(
                cis_left,
                cis_right,
                dvs_master_bgr=dvs_master_bgr,
                dvs_slave_bgr=dvs_slave_bgr,
            )
        if not self.enable_depth:
            raise MappingUnavailable("dvs-to-cis 需要深度匹配器")
        (
            depth_left,
            depth_right,
            rect_left,
            rect_right,
        ) = self._depth_from_cis_stereo(cis_left, cis_right)
        # Same-side rendering: CIS left/depth -> DVS master, and
        # CIS right/depth -> DVS slave. This keeps the cross-modal baseline at
        # about 22 mm instead of rendering one left-view pointcloud across the
        # full 138 mm stereo baseline into the opposite DVS.
        left_points_ref, left_colors_bgr = self._depth_points_in_reference(
            depth_left,
            rect_left,
            side="left",
        )
        right_points_ref, right_colors_bgr = self._depth_points_in_reference(
            depth_right,
            rect_right,
            side="right",
        )
        master_base, master_z = self._rasterize_to_dvs(
            "dvs_master",
            left_points_ref,
            left_colors_bgr,
        )
        slave_base, slave_z = self._rasterize_to_dvs(
            "dvs_slave",
            right_points_ref,
            right_colors_bgr,
        )
        valid_left_count = int(np.isfinite(depth_left).sum())
        valid_right_count = int(np.isfinite(depth_right).sum())
        valid_count = valid_left_count + valid_right_count
        total_rect = depth_left.size + depth_right.size
        finite_depths = np.concatenate(
            (
                depth_left[np.isfinite(depth_left)],
                depth_right[np.isfinite(depth_right)],
            )
        )
        stats: dict[str, Any] = {
            "direction": direction,
            "depth_valid_pixels": valid_count,
            "depth_valid_percent": valid_count * 100.0 / total_rect,
            "depth_left_valid_percent": valid_left_count
            * 100.0
            / depth_left.size,
            "depth_right_valid_percent": valid_right_count
            * 100.0
            / depth_right.size,
            "depth_median_m": (
                float(np.median(finite_depths)) if finite_depths.size else None
            ),
            "dvs_master_coverage_percent": float(
                np.isfinite(master_z).sum() * 100.0 / master_z.size
            ),
            "dvs_slave_coverage_percent": float(
                np.isfinite(slave_z).sum() * 100.0 / slave_z.size
            ),
            "rectified_size": [self.RECT_WIDTH, self.RECT_HEIGHT],
            "f_rect_px": self.f_rect,
            "baseline_m": self.baseline_m,
            "num_disparities": self.num_disparities,
            "depth_range_m": [self.min_depth_m, self.max_depth_m],
        }
        if direction == "cis-to-dvs":
            master_panel, master_pos, master_neg = self._polarity_overlay(
                master_base, dvs_master_bgr
            )
            slave_panel, slave_pos, slave_neg = self._polarity_overlay(
                slave_base, dvs_slave_bgr
            )
            stats.update(
                {
                    "master_positive_pixels": master_pos,
                    "master_negative_pixels": master_neg,
                    "slave_positive_pixels": slave_pos,
                    "slave_negative_pixels": slave_neg,
                }
            )
        else:
            (
                master_panel_full,
                master_pos,
                master_neg,
                master_events,
            ) = self._project_dvs_events_to_cis_left(
                "dvs_master",
                dvs_master_bgr,
                master_z,
                cis_left,
            )
            (
                slave_panel_full,
                slave_pos,
                slave_neg,
                slave_events,
            ) = self._project_dvs_events_to_cis_left(
                "dvs_slave",
                dvs_slave_bgr,
                slave_z,
                cis_left,
            )
            master_panel = cv2.resize(
                master_panel_full, (640, 360), interpolation=cv2.INTER_AREA
            )
            slave_panel = cv2.resize(
                slave_panel_full, (640, 360), interpolation=cv2.INTER_AREA
            )
            stats.update(
                {
                    "master_events_total": master_events,
                    "master_events_mapped": master_pos + master_neg,
                    "master_events_without_depth": max(
                        0, master_events - master_pos - master_neg
                    ),
                    "slave_events_total": slave_events,
                    "slave_events_mapped": slave_pos + slave_neg,
                    "slave_events_without_depth": max(
                        0, slave_events - slave_pos - slave_neg
                    ),
                }
            )
        return MappingResult(
            direction=direction,
            panels=(master_panel, slave_panel),
            depth_preview=self._depth_preview(depth_left),
            stats=stats,
        )


class MappingWorker:
    """Low-rate background processor that never blocks preview or recording."""

    def __init__(
        self,
        cis_source: Any,
        dvs_source: Any,
        *,
        direction: str,
        calibration_path: Path | str = DEFAULT_CALIBRATION,
        min_depth_m: float = 0.35,
        max_depth_m: float = 5.0,
        target_fps: float = 25.0,
        plane_depth_m: float | None = 0.55,
    ) -> None:
        if direction not in ENABLED_MAPPING_DIRECTIONS:
            raise ValueError(direction)
        self.cis_source = cis_source
        self.dvs_source = dvs_source
        self.direction = direction
        self.calibration_path = Path(calibration_path)
        self.min_depth_m = float(min_depth_m)
        self.max_depth_m = float(max_depth_m)
        self.plane_depth_m = (
            None if plane_depth_m is None else float(plane_depth_m)
        )
        if self.plane_depth_m is not None and self.plane_depth_m < 0.05:
            raise ValueError("稠密映射工作距离必须 >= 0.05 m，或设为 None")
        self.target_period = 1.0 / max(1.0, float(target_fps))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._snapshot = MappingSnapshot(sequence=0)
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="sensor-studio-v3-mapping",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def latest(self) -> MappingSnapshot:
        with self._lock:
            return self._snapshot

    def _publish(self, snapshot: MappingSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def _run(self) -> None:
        try:
            engine = MappingEngine(
                self.calibration_path,
                min_depth_m=self.min_depth_m,
                max_depth_m=self.max_depth_m,
                enable_depth=self.direction == "dvs-to-cis",
                plane_depth_m=self.plane_depth_m,
            )
        except Exception as exc:
            self._publish(
                MappingSnapshot(
                    sequence=0,
                    error=f"Mapping 初始化失败: {exc}",
                )
            )
            return

        last_cis_sequence = -1
        sequence = 0
        fps = 0.0
        last_process_time = 0.0
        next_allowed = time.monotonic()
        while not self._stop.is_set():
            cis_sequence = self.cis_source.latest_frame_sequence()
            if cis_sequence == 0 or cis_sequence == last_cis_sequence:
                self._stop.wait(0.008)
                continue
            now = time.monotonic()
            if now < next_allowed:
                self._stop.wait(min(0.02, next_allowed - now))
                continue
            cis_sequence, cis_frame = self.cis_source.latest_frame_packet()
            if cis_frame is None or cis_sequence == last_cis_sequence:
                self._stop.wait(0.002)
                continue
            last_cis_sequence = cis_sequence
            slave_frame, master_frame = self.dvs_source.latest_frames()
            started = time.monotonic()
            try:
                result = engine.process(
                    cis_frame,
                    dvs_master_bgr=master_frame,
                    dvs_slave_bgr=slave_frame,
                    direction=self.direction,
                )
                elapsed = time.monotonic() - started
                processing_ms = elapsed * 1000.0
                if last_process_time > 0 and elapsed > 0:
                    instant_fps = 1.0 / elapsed
                    fps = instant_fps if fps == 0 else fps * 0.85 + instant_fps * 0.15
                last_process_time = started
                sequence += 1
                result.stats["processing_ms"] = processing_ms
                result.stats["processing_fps"] = fps
                result.stats["cis_sequence"] = cis_sequence
                self._publish(
                    MappingSnapshot(
                        sequence=sequence,
                        result=result,
                        processing_ms=processing_ms,
                        processing_fps=fps,
                    )
                )
            except Exception as exc:
                log.exception("Live mapping frame failed")
                self._publish(
                    MappingSnapshot(
                        sequence=sequence,
                        error=f"Mapping 帧处理失败: {exc}",
                        processing_ms=(time.monotonic() - started) * 1000.0,
                        processing_fps=fps,
                    )
                )
            next_allowed = max(
                time.monotonic() + 0.002,
                started + self.target_period,
            )
