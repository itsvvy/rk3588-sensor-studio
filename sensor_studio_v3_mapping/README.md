# Sensor Studio v3 mapping monitor

`sensor_studio_v3_mapping` is an independent experiment built on the accepted
`sensor_studio_v3_trailtest` package. It keeps the TRAIL 20 ms settings,
hot-pixel masks, hardware DVS master/slave synchronization, CIS recording, IMU
recording, and `SPACE` recording control unchanged.

When `--mapping-direction` is supplied, the launcher opens a second top-level
GTK window named **DVS / CIS Mapping Monitor**. Recording continues in the
original window; mapping runs in one background worker, drops frames when it
is slower than CIS, and never back-pressures recording.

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
2. Rectify both CIS views and compute one CIS-stereo disparity/depth field on a
   640x360 grid. The green channel and CLAHE match the reviewed calibration
   data's robustness to magenta flashing screens.
3. Back-project finite CIS depth values into the common `dvs_master` 3D frame.
4. Project those 3D points through `dvs_master` and `dvs_slave` intrinsics,
   distortion, and extrinsics, using a nearest-depth z-buffer. No separate
   dense DVS-stereo depth is computed.
5. `cis-to-dvs` uses the projected CIS grayscale as the base for each DVS grid
   and overlays live ON events in blue and OFF events in red.
6. `dvs-to-cis` unprojects each active DVS pixel with the depth previously
   projected to that DVS grid, then projects it into the original CIS left
   image. Only DVS events that land on a depth-supported DVS pixel are drawn.

The depth heatmap at the bottom is diagnostic. It shows where geometry exists;
black means no accepted stereo depth, not zero metres.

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
scenes. Change the depth limits to match the actual scene; the monitored rate
and frame cost are shown in the window header.

The Python environment used for recording needs `cv2` (for example the system
`python3-opencv` package or `opencv-python-headless`). Without OpenCV the
normal recorder still works; only the mapping window reports that the live
mapper is unavailable.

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
