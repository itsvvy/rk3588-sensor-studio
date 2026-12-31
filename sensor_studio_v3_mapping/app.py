from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Sequence

from sensor_studio_v3_trailtest import app as base_app
from sensor_studio_v3_trailtest.controller import RecordingController, StudioState
from sensor_studio_v3_trailtest.sources import (
    CisSource,
    DEFAULT_DVS_BIASES,
    DualDvsSource,
    ImuSource,
    SyntheticDualDvsSource,
    prewarm_recording_backends,
)

from .mapping import (
    DEFAULT_CALIBRATION,
    MAPPING_DIRECTIONS,
    MappingSnapshot,
    MappingWorker,
)


log = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = base_app.build_parser()
    parser.description = (
        "Sensor Studio v3 trailtest recording plus an independent live "
        "CIS/DVS mapping monitor"
    )
    parser.add_argument(
        "--mapping-direction",
        choices=MAPPING_DIRECTIONS,
        default="off",
        help=(
            "Enable the independent mapping window: cis-to-dvs projects CIS "
            "stereo depth into both DVS cameras; dvs-to-cis projects each DVS "
            "event stream into the CIS left image; off keeps trailtest behavior"
        ),
    )
    parser.add_argument(
        "--mapping-calibration",
        type=Path,
        default=DEFAULT_CALIBRATION,
        help="JSON calibration derived from four_camera_joint.yaml",
    )
    parser.add_argument(
        "--mapping-min-depth-m",
        type=float,
        default=0.35,
        help="Closest depth considered by live stereo matching",
    )
    parser.add_argument(
        "--mapping-max-depth-m",
        type=float,
        default=5.0,
        help="Farthest depth retained in the live mapping view",
    )
    parser.add_argument(
        "--mapping-fps",
        type=float,
        default=25.0,
        help="Maximum mapping-monitor processing rate; frames are dropped",
    )
    parser.add_argument(
        "--mapping-plane-depth-m",
        type=float,
        default=0.55,
        help=(
            "Working distance for dense cis-to-dvs translation compensation; "
            "0 uses the DSEC far-field pure-rotation approximation"
        ),
    )
    return parser


def _mapping_report(snapshot: MappingSnapshot, direction: str) -> dict:
    report = {
        "direction": direction,
        "ready": snapshot.result is not None and snapshot.error is None,
        "error": snapshot.error,
        "sequence": snapshot.sequence,
        "processing_ms": snapshot.processing_ms,
        "processing_fps": snapshot.processing_fps,
    }
    if snapshot.result is not None:
        report["stats"] = snapshot.result.stats
    return report


def run(args: argparse.Namespace) -> int:
    if args.mapping_direction == "off":
        # No frame tap, worker, or second window: retain trailtest unchanged.
        return base_app.run(args)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    output_root = base_app._choose_output_root(args.output_root)
    log.info("Recording output root: %s", output_root)
    log.info(
        "Mapping monitor enabled: direction=%s calibration=%s",
        args.mapping_direction,
        args.mapping_calibration,
    )
    prewarm_recording_backends()
    if args.startup_settle_seconds > 0:
        time.sleep(args.startup_settle_seconds)

    requested_biases = {
        "bias_diff": (
            args.dvs_bias_diff
            if args.dvs_bias_diff is not None
            else DEFAULT_DVS_BIASES["bias_diff"]
        ),
        "bias_diff_on": (
            args.dvs_bias_diff_on
            if args.dvs_bias_diff_on is not None
            else DEFAULT_DVS_BIASES["bias_diff_on"]
        ),
        "bias_diff_off": (
            args.dvs_bias_diff_off
            if args.dvs_bias_diff_off is not None
            else DEFAULT_DVS_BIASES["bias_diff_off"]
        ),
        "bias_fo": (
            args.dvs_bias_fo
            if args.dvs_bias_fo is not None
            else DEFAULT_DVS_BIASES["bias_fo"]
        ),
        "bias_hpf": (
            args.dvs_bias_hpf
            if args.dvs_bias_hpf is not None
            else DEFAULT_DVS_BIASES["bias_hpf"]
        ),
        "bias_refr": (
            args.dvs_bias_refr
            if args.dvs_bias_refr is not None
            else DEFAULT_DVS_BIASES["bias_refr"]
        ),
    }

    if args.synthetic:
        sources = [
            SyntheticDualDvsSource(),
            CisSource(
                "",
                synthetic=True,
                fps=args.cis_fps,
                show_preview=not args.headless and args.cis_preview,
                capture_latest=True,
            ),
            ImuSource("", args.imu_baud, synthetic=True),
        ]
    else:
        sources = [
            DualDvsSource(
                args.dvs_master_serial,
                args.dvs_slave_serial,
                args.dvs_event_rate,
                backend=args.dvs_backend,
                sync_delay_seconds=args.dvs_sync_delay_seconds,
                trail_filter_enabled=args.dvs_trail_filter == "trail",
                trail_filter_threshold_us=args.dvs_trail_threshold_us,
                biases=requested_biases,
            ),
            CisSource(
                args.cis_device,
                fps=args.cis_fps,
                show_preview=not args.headless and args.cis_preview,
                capture_latest=True,
            ),
            ImuSource(args.imu_device, args.imu_baud),
        ]

    cis_source = sources[1]
    dvs_source = sources[0]
    open_order = sorted(
        sources,
        key=lambda source: {"cis": 0, "dvs": 1, "imu": 2}[source.name],
    )
    for source in open_order:
        source.open()

    mapper = MappingWorker(
        cis_source,
        dvs_source,
        direction=args.mapping_direction,
        calibration_path=args.mapping_calibration,
        min_depth_m=args.mapping_min_depth_m,
        max_depth_m=args.mapping_max_depth_m,
        target_fps=args.mapping_fps,
        plane_depth_m=(
            None
            if args.mapping_plane_depth_m <= 0.0
            else args.mapping_plane_depth_m
        ),
    )
    mapper.start()

    config = {
        "backend": "synthetic" if args.synthetic else "hardware",
        "dvs_master_serial": args.dvs_master_serial,
        "dvs_slave_serial": args.dvs_slave_serial,
        "dvs_sync_delay_seconds": args.dvs_sync_delay_seconds,
        "dvs_event_rate": args.dvs_event_rate,
        "dvs_backend": args.dvs_backend,
        "dvs_trail_filter": args.dvs_trail_filter,
        "dvs_trail_threshold_us": args.dvs_trail_threshold_us,
        "dvs_biases": requested_biases,
        "cis_device": args.cis_device,
        "cis_mode": f"2560x720 JPEG @ {args.cis_fps}fps -> H.264 MKV",
        "imu_device": args.imu_device,
        "imu_baud": args.imu_baud,
        "sync_preroll_seconds": args.sync_preroll_seconds,
        "cis_preview": args.cis_preview,
        "startup_settle_seconds": args.startup_settle_seconds,
        "mapping_direction": args.mapping_direction,
        "mapping_calibration": str(args.mapping_calibration),
        "mapping_depth_range_m": [
            args.mapping_min_depth_m,
            args.mapping_max_depth_m,
        ],
        "mapping_target_fps": args.mapping_fps,
        "mapping_plane_depth_m": (
            None
            if args.mapping_plane_depth_m <= 0.0
            else args.mapping_plane_depth_m
        ),
    }
    controller = RecordingController(
        sources=sources,
        output_root=output_root,
        name=args.name,
        synthetic=args.synthetic,
        config=config,
        preroll_seconds=args.sync_preroll_seconds,
    )
    controller.mark_started()

    try:
        if args.headless:
            if args.preview_only_seconds > 0:
                if not base_app._wait_until_ready(
                    controller,
                    timeout=args.startup_timeout_seconds,
                    require_storage=False,
                ):
                    report = base_app._preview_report(
                        controller, elapsed_seconds=0.0
                    )
                    report["valid"] = False
                    report["error"] = "传感器在超时前未全部就绪"
                    report["mapping"] = _mapping_report(
                        mapper.latest(), args.mapping_direction
                    )
                    if args.preview_report is not None:
                        args.preview_report.write_text(
                            json.dumps(report, ensure_ascii=False, indent=2)
                            + "\n",
                            encoding="utf-8",
                        )
                    print(json.dumps(report, ensure_ascii=False))
                    return 2
                preview_start = time.monotonic()
                while (
                    time.monotonic() - preview_start
                    < args.preview_only_seconds
                ):
                    controller.tick()
                    time.sleep(0.05)
                report = base_app._preview_report(
                    controller,
                    elapsed_seconds=time.monotonic() - preview_start,
                )
                mapping_report = _mapping_report(
                    mapper.latest(), args.mapping_direction
                )
                report["mapping"] = mapping_report
                report["valid"] = bool(report["valid"] and mapping_report["ready"])
                if args.preview_report is not None:
                    args.preview_report.write_text(
                        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8",
                    )
                print(json.dumps(report, ensure_ascii=False))
                return 0 if report["valid"] else 6
            if not base_app._wait_until_ready(
                controller,
                timeout=args.startup_timeout_seconds,
            ):
                controller.message = "传感器或存储在超时前未就绪"
                log.error(controller.message)
                return 2
            if not controller.start_recording():
                log.error(controller.message)
                return 3
            deadline = time.monotonic() + max(0.1, args.auto_record_seconds)
            while (
                time.monotonic() < deadline
                and controller.state == StudioState.RECORDING
            ):
                controller.tick()
                time.sleep(0.05)
            return 0 if controller.state == StudioState.EXIT else 4

        from .ui import MappingStudioWindow

        MappingStudioWindow(controller, sources, mapper).run()
        return (
            0
            if controller.state in {StudioState.EXIT, StudioState.FAULT}
            else 5
        )
    finally:
        mapper.stop()


def main(argv: Sequence[str] | None = None) -> int:
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
