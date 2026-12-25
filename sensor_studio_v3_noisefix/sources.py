from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from sensor_studio_v3.recording import SessionRecorder
from sensor_studio_v3.sources import DvsSource, DualDvsSource


log = logging.getLogger(__name__)
CONFIG_DIR = Path(__file__).resolve().parent / "config"
DEFAULT_BIAS_FILE = Path(
    os.environ.get(
        "SENSOR_STUDIO_DVS_BIAS_FILE",
        CONFIG_DIR / "genx320mp_calibration_low_noise.bias",
    )
)
DEFAULT_HOT_PIXELS_FILE = Path(
    os.environ.get(
        "SENSOR_STUDIO_DVS_HOT_PIXELS_FILE",
        CONFIG_DIR / "dvs_hot_pixels.json",
    )
)


def parse_bias_file(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "%" in line:
            value_text, name = line.split("%", 1)
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                raise ValueError(f"invalid bias line: {raw_line!r}")
            value_text, name = parts
        name = name.strip()
        if not name:
            raise ValueError(f"missing bias name: {raw_line!r}")
        values[name] = int(value_text.strip(), 0)
    return values


def write_bias_file(path: Path, biases: dict[str, int]) -> None:
    order = (
        "bias_fo",
        "bias_hpf",
        "bias_diff_on",
        "bias_diff_off",
        "bias_diff",
        "bias_refr",
    )
    names = [name for name in order if name in biases]
    names.extend(sorted(name for name in biases if name not in names))
    lines = [f"{int(biases[name]):>3} % {name}" for name in names]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_hot_pixels(path: Path) -> dict[str, list[tuple[int, int]]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw_cameras = payload.get("cameras", payload)
    cameras: dict[str, list[tuple[int, int]]] = {}
    for serial, coordinates in raw_cameras.items():
        if not isinstance(coordinates, list):
            continue
        cameras[str(serial)] = [
            (int(item[0]), int(item[1]))
            for item in coordinates
            if len(item) >= 2
        ]
    return cameras


class ConfiguredDvsSource(DvsSource):
    def __init__(
        self,
        serial: str = "",
        event_rate: int = 0,
        backend: str = "auto",
        role: str = "slave",
        *,
        bias_file: Path | str | None = None,
        hot_pixels_file: Path | str | None = None,
    ) -> None:
        super().__init__(
            serial=serial,
            event_rate=event_rate,
            backend=backend,
            role=role,
        )
        self.bias_file = Path(bias_file) if bias_file else None
        self.hot_pixels_file = (
            Path(hot_pixels_file) if hot_pixels_file else None
        )
        self.biases: dict[str, int] = {}
        self.digital_masks: list[tuple[int, int]] = []

    def open(self) -> None:
        super().open()
        if not self.ready:
            return
        try:
            biases = self._device.get_i_ll_biases()
            if biases is None:
                raise RuntimeError("DVS设备没有bias接口")
            if self.bias_file is not None:
                desired = parse_bias_file(self.bias_file)
                for name, value in desired.items():
                    biases.set(name, value)
            self.biases = {
                str(name): int(value)
                for name, value in biases.get_all_biases().items()
            }
            if self.bias_file is not None:
                for name, value in parse_bias_file(self.bias_file).items():
                    if self.biases.get(name) != value:
                        raise RuntimeError(
                            f"bias未生效: {name}={self.biases.get(name)}, 期望{value}"
                        )
            self._apply_hot_pixels()
            log.info(
                "%s bias profile=%s actual=%s hotpixels=%d",
                self.stream_name,
                str(self.bias_file) if self.bias_file else "unchanged",
                self.biases,
                len(self.digital_masks),
            )
        except Exception as exc:
            self._set_error(f"DVS降噪配置失败: {exc}")
            self.close()

    def _apply_hot_pixels(self) -> None:
        self.digital_masks = []
        if self.hot_pixels_file is None:
            return
        masks_by_camera = load_hot_pixels(self.hot_pixels_file)
        requested = masks_by_camera.get(self.serial, [])
        if not requested:
            return
        facility = self._device.get_i_digital_event_mask()
        if facility is None:
            raise RuntimeError("DVS设备没有数字事件掩码接口")
        slots = facility.get_pixel_masks()
        if not slots:
            raise RuntimeError("DVS数字事件掩码槽位为空")
        for slot in slots:
            slot.set_mask(0, 0, False)
        if len(requested) > len(slots):
            log.warning(
                "%s hot-pixel list truncated %d -> %d hardware slots",
                self.stream_name,
                len(requested),
                len(slots),
            )
        for slot, (x, y) in zip(slots, requested):
            if not (0 <= x < self.width and 0 <= y < self.height):
                raise RuntimeError(f"热点坐标越界: ({x}, {y})")
            slot.set_mask(x, y, True)
        for slot in slots:
            x, y, enabled = slot.get_mask()
            if enabled:
                self.digital_masks.append((int(x), int(y)))

    def start_recording(self, session: SessionRecorder) -> None:
        assert session.paths is not None
        bias_path = session.paths.session_dir / "dvs" / f"{self.role}.bias"
        write_bias_file(bias_path, self.biases)
        noise_config: dict[str, Any] = session.config.setdefault(
            "dvs_noise_control", {}
        )
        noise_config[self.role] = {
            "serial": self.serial,
            "bias_profile": (
                str(self.bias_file) if self.bias_file is not None else None
            ),
            "hot_pixels_file": (
                str(self.hot_pixels_file)
                if self.hot_pixels_file is not None
                else None
            ),
            "actual_biases": dict(self.biases),
            "actual_bias_file": str(bias_path.relative_to(session.paths.session_dir)),
            "digital_masks": [list(item) for item in self.digital_masks],
        }
        session.log(
            f"{self.stream_name} noise settings saved: biases={self.biases}, "
            f"masks={len(self.digital_masks)}"
        )
        super().start_recording(session)

    def stats(self) -> dict[str, Any]:
        result = super().stats()
        result.update(
            {
                "bias_profile": (
                    str(self.bias_file)
                    if self.bias_file is not None
                    else None
                ),
                "actual_biases": dict(self.biases),
                "hot_pixels_file": (
                    str(self.hot_pixels_file)
                    if self.hot_pixels_file is not None
                    else None
                ),
                "digital_mask_count": len(self.digital_masks),
                "digital_masks": [list(item) for item in self.digital_masks],
            }
        )
        return result


class NoiseFixDualDvsSource(DualDvsSource):
    def __init__(
        self,
        master_serial: str,
        slave_serial: str,
        event_rate: int = 0,
        backend: str = "auto",
        sync_delay_seconds: float = 1.5,
        *,
        bias_file: Path | str | None = DEFAULT_BIAS_FILE,
        hot_pixels_file: Path | str | None = DEFAULT_HOT_PIXELS_FILE,
    ) -> None:
        super().__init__(
            master_serial,
            slave_serial,
            event_rate,
            backend=backend,
            sync_delay_seconds=sync_delay_seconds,
        )
        self.slave = ConfiguredDvsSource(
            slave_serial,
            event_rate,
            backend=backend,
            role="slave",
            bias_file=bias_file,
            hot_pixels_file=hot_pixels_file,
        )
        self.master = ConfiguredDvsSource(
            master_serial,
            event_rate,
            backend=backend,
            role="master",
            bias_file=bias_file,
            hot_pixels_file=hot_pixels_file,
        )

