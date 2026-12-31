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
   Same-side pairing is fixed: left CIS <-> DVS master and right CIS <->
   DVS slave.
2. At startup, unproject every pixel of each native 320x320 DVS grid through
   that DVS camera's intrinsics/distortion, rotate the ray into the paired CIS
   camera using the calibrated relative rotation, and project it through the
   CIS intrinsics/distortion. This creates one static floating-point
   `map_x/map_y` table per side.
3. At runtime, `cis-to-dvs` only performs two dense `cv2.remap` calls (left CIS
   to DVS master, right CIS to DVS slave). No stereo matching, CLAHE, depth
   pointcloud, z-buffer, or hole filling runs in this direction.
4. OFF events are painted pure red and ON events pure blue directly over the
   remapped RGB image, following DSEC-Detection. The two native 320x320 views
   are placed side by side without decorative framing.
5. This is a pure-rotation homography and intentionally ignores the small
   same-side translation (about 22 mm). It therefore gives the dense, smooth
   DSEC-Detection appearance; very close objects can show a small parallax
   approximation error.
6. `dvs-to-cis` is still the optional depth-aware path: it runs the slower
   left/right CIS stereo matchers and reprojects only depth-supported DVS
   events into the CIS left image. It is not used by `cis-to-dvs`.

The mapping window intentionally contains no depth heatmap. For `cis-to-dvs`
the only black pixels are positions outside the calibrated CIS/DVS field of
view overlap (about 17-19% of the native DVS grid in the reviewed sample); they
are not depth holes. No image is stretched to force the 16:9 CIS and 1:1 DVS
grids to share a shape.

## Mapping options

```text
--mapping-direction off|cis-to-dvs|dvs-to-cis
--mapping-calibration PATH
--mapping-min-depth-m 0.35
--mapping-max-depth-m 5.0
--mapping-fps 25
```

`cis-to-dvs` does not use the two depth-limit options. They apply only to the
slower `dvs-to-cis` path, which uses OpenCV `StereoSGBM`; the reviewed offline
mapping archive used a separate local block matcher whose notebook/source was
not included. The monitored rate and frame cost remain internal statistics and
are written by headless checks.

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

The report includes `mapping.ready`, processing rate/cost, mapped coverage of
each DVS grid, and event counts. Depth statistics appear only for
`dvs-to-cis`.
