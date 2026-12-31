# Sensor Studio v3 mapping monitor

`sensor_studio_v3_mapping` is the optional mapping-monitor variant built on the
accepted `sensor_studio_v3_trailtest` package. It keeps the TRAIL 20 ms
settings, hot-pixel masks, hardware DVS master/slave synchronization, CIS
recording, IMU recording, and `SPACE` recording control unchanged.

When `--mapping-direction` is supplied, the launcher opens a second top-level
GTK window named **DVS Mapping Monitor**. Its content is only the mapping
picture: no borders, titles, statistics, depth inset, or detection boxes.
The two native panels are displayed at 1.5x zoom (960x480 total for
`cis-to-dvs`) with cubic display interpolation; the mapping grids and worker
cost remain unchanged.
Recording continues in the original window; mapping runs in one background
worker, drops frames when it is slower than CIS, and never back-pressures
recording.

## Start

Choose exactly one direction with the single option:

```bash
# Dense CIS left/right RGB -> same-side native DVS master/slave grids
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
   that DVS camera's intrinsics/distortion. Intersect the ray with a
   fronto-parallel plane at `--mapping-plane-depth-m`, transform the resulting
   3D point into the paired CIS camera using the full calibrated `R,t`, and
   project it through the CIS intrinsics/distortion. This creates one static
   floating-point `map_x/map_y` table per side.
3. At runtime, `cis-to-dvs` only performs two dense `cv2.remap` calls (left CIS
   to DVS master, right CIS to DVS slave). No stereo matching, CLAHE, depth
   pointcloud, z-buffer, or hole filling runs in this direction.
4. OFF events are painted pure red and ON events pure blue directly over the
   remapped RGB image, following DSEC-Detection. The two native 320x320 views
   are placed side by side without decorative framing.
5. The full translation is needed for this rig. Unlike DSEC's horizontally
   arranged same-side cameras, the CIS cameras here sit about 22 mm below
   their paired DVS cameras, producing a vertical parallax of roughly 14 DVS
   pixels at 0.55 m. The plane-distance compensation moves the dense CIS
   picture down onto the DVS event view while retaining the fast two-remap
   runtime. It is exact for a fronto-parallel surface at that distance and an
   approximation for other depths. Passing plane depth `0` restores the
   far-field pure-rotation approximation.
6. `dvs-to-cis` is still the optional depth-aware path: it runs the slower
   left/right CIS stereo matchers and reprojects only depth-supported DVS
   events into the CIS left image. It is not used by `cis-to-dvs`.

The mapping window intentionally contains no depth heatmap. For `cis-to-dvs`
the only black pixels are positions outside the calibrated CIS/DVS field of
view overlap (about 13-16% of the native DVS grid in the reviewed sample); they
are not depth holes. No image is stretched to force the 16:9 CIS and 1:1 DVS
grids to share a shape.

## Verified behaviour and performance

- On the RK3588 module, `cis-to-dvs` was exercised with the close-range
  flashing checkerboard. Same-side horizontal alignment was observed; the
  initial all-vertical offset came from ignoring the 22 mm same-side baseline
  and was corrected by plane-distance compensation.
- The main DVS window remains at native 320x320 per camera inside its
  760x520 window. The mapping window displays each 320x320 panel at 1.5x
  (480x480 each, 960x480 total) without changing the mapping grid.
- Sparse depth-point rendering was replaced by a cached dense plane homography.
  On the macOS CPU development check, processing one reviewed 2560x720 sample
  frame dropped from about 95 ms/frame to 1.45 ms/frame. This is an offline
  host measurement, not a guaranteed RK3588 frame rate.
- The mapping worker consumes the already cleaned DVS preview frames, so hot
  pixel masks and the 3x3 neighbor filter apply equally to the main and mapping
  windows. Recorded RAW is not modified.

The dense `cis-to-dvs` route is intended for fast alignment and visual fusion.
It assumes a fronto-parallel surface at the configured working distance. If a
scene spans very different depths, a single plane distance cannot align every
object simultaneously; that case requires a future per-pixel-depth
`cis-to-dvs` mode. It does not change the separate `dvs-to-cis` route.

## Mapping options

```text
--mapping-direction off|cis-to-dvs|dvs-to-cis
--mapping-calibration PATH
--mapping-min-depth-m 0.35
--mapping-max-depth-m 5.0
--mapping-fps 25
--mapping-plane-depth-m 0.55
```

`--mapping-plane-depth-m` is the working distance for dense `cis-to-dvs`
translation compensation. Tune it to the distance of the surface being
checked; `0.55` suits the reviewed 0.5-0.6 m checkerboard. Setting it to zero
uses rotation only. `cis-to-dvs` does not use the other two depth-limit
options; those apply only to slower `dvs-to-cis`, which uses OpenCV
`StereoSGBM`. The reviewed offline mapping archive used a separate local block
matcher whose notebook/source was not included. Monitoring rate and frame cost
remain internal statistics and are written by headless checks.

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
