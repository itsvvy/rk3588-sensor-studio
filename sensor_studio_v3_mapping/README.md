# Sensor Studio v3 mapping monitor

`sensor_studio_v3_mapping` is an independent experiment built on the accepted
`sensor_studio_v3_trailtest` package. It keeps the TRAIL 20 ms settings,
hot-pixel masks, hardware DVS master/slave synchronization, CIS recording, IMU
recording, and `SPACE` recording control unchanged.

When `--mapping-direction` is supplied, the launcher opens a second top-level
GTK window named **DVS Mapping Monitor**. Its content is only the mapping
picture: no borders, titles, statistics, depth inset, or detection boxes.
Recording continues in the original window; mapping runs in one background
worker, drops frames when it is slower than CIS, and never back-pressures
recording.

## Start

Choose exactly one direction with the single option:

```bash
# CIS stereo depth -> reproject into DVS master and DVS slave
./start_sensor_studio_v3_mapping.sh \
  --mapping-direction cis-to-dvs

# DVS master/slave events -> reproject into the original CIS left image
./start_sensor_studio_v3_mapping.sh \
  --mapping-direction dvs-to-cis
```

Omit `--mapping-direction` (or use `off`) to get the unchanged trailtest
launcher behavior. Other trailtest options such as `--name`,
`--output-root`, `--cis-preview`, and `--mapping-fps` can be combined with it.

## Live mapping data path

The accepted five-pose calibration is bundled as JSON. Its convention is
`X_dvs_master = R @ X_camera + t`.

1. Split the decoded 2560x720 CIS frame into left and right 1280x720 views.
2. Rectify both CIS views on a 640x360 grid. Compute a left-referenced disparity
   and a right-referenced disparity, then convert each into depth. The green
   channel and CLAHE match the reviewed calibration data's robustness to
   magenta flashing screens.
3. Back-project finite left depth into the common `dvs_master` 3D frame, and
   finite right depth into the same reference frame through the right-camera
   pose.
4. Render the left CIS pointcloud to **DVS master** and the right CIS
   pointcloud to **DVS slave**, using each DVS camera's intrinsics, distortion,
   and extrinsics plus a nearest-depth z-buffer. This is the same-side pairing:
   left CIS <-> DVS master and right CIS <-> DVS slave. No separate dense
   DVS-stereo depth is computed.
5. `cis-to-dvs` follows DSEC-Detection: the projected CIS RGB image is the
   base for each native DVS grid, then live OFF events are painted pure red and
   ON events pure blue directly over it. The two 320x320 native views are
   placed side by side without decorative framing.
6. `dvs-to-cis` unprojects each active DVS pixel with the depth previously
   projected to that DVS grid, then projects it into the original CIS left
   image. Only DVS events that land on a depth-supported DVS pixel are drawn.

The mapping window intentionally contains no depth heatmap. Depth and coverage
remain available to programmatic consumers and in the headless report. Pixels
that cannot be projected remain black; no image is stretched to force the
16:9 CIS and 1:1 DVS grids to share a shape.

## Mapping options

```text
--mapping-direction off|cis-to-dvs|dvs-to-cis
--mapping-calibration PATH
--mapping-min-depth-m 0.35
--mapping-max-depth-m 5.0
--mapping-fps 12
```

The live implementation uses OpenCV `StereoSGBM` so it can run inside the
recorder. The reviewed offline mapping archive used a separate local block
matcher whose notebook/source was not included with the archive. Therefore the
projection and visualization path is the reviewed geometry, while live depth
quality is expected to differ and must be checked on the RK3588 with real
scenes. Change the depth limits to match the actual scene. The monitored rate
and frame cost remain internal statistics and are written by headless checks.

The Python environment used for recording needs `cv2` (for example the system
`python3-opencv` package or `opencv-python-headless`). Without OpenCV the
normal recorder still works; the mapping window stays blank and the worker
error is logged.

## Headless check

```bash
./start_sensor_studio_v3_mapping.sh \
  --headless \
  --preview-only-seconds 5 \
  --mapping-direction cis-to-dvs \
  --preview-report /tmp/v3_mapping_preview.json
```

The report includes `mapping.ready`, processing rate/cost, valid depth
percentage, DVS coverage, and mapped-event counts.
