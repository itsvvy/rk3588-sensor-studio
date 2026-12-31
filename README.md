# RK3588 Sensor Studio Experiment Archive

This repository records the RK3588 unified DVS/CIS/IMU sensor launcher and
selected hardware capture sessions. It is an experiment archive, not a
portable software distribution.

## Repository scope

- `start_sensor_studio.sh`: original v1 launcher entry point.
- `sensor_studio/`: original v1 application, preserved from the accepted
  baseline.
- `start_sensor_studio_v2.sh`: independent synchronized-recording launcher.
- `sensor_studio_v2/`: optimized v2 application with preroll, common-window
  validation, source-level CIS timing, and asynchronous IMU storage.
- `start_sensor_studio_v3.sh`: dual-DVS unified launcher.
- `sensor_studio_v3/`: v3 application with hardware-synchronized DVS
  Master/Slave capture, two RAW outputs, CIS preview/recording, IMU recording,
  and the v2 software-coordinated common window.
- `start_sensor_studio_v3_trailtest.sh` and
  `sensor_studio_v3_trailtest/`: v3 experiment variant with hardware
  `TRAIL 20 ms`, explicit GenX320MP default bias configuration with CLI
  overrides, per-camera dark-frame hot-pixel masks, and a 3x3 spatial-neighbor
  cleanup stage in the live preview. The original v3 package remains the
  accepted baseline.
- `start_sensor_studio_v3_mapping.sh` and `sensor_studio_v3_mapping/`:
  trailtest-based mapping-monitor variant. The single
  `--mapping-direction cis-to-dvs|dvs-to-cis` option opens a second content-only
  mapping window; omitting it keeps the accepted trailtest path unchanged.
- `tests/`: CPU-only unit tests for controller behavior and the native frame
  builder.
- `environment/requirements.txt`: Python environment snapshot from the RK3588.
- `YYYY-MM-DD_HH-MM-SS/`: selected real capture sessions.

The original standalone scripts and the OpenEB source tree are not included.
The recorded environment expects the existing `/home/astri/myenv` and
`/home/astri/openeb` installations on the RK3588 host.

## V3 mapping monitor

`sensor_studio_v3_mapping` adds a separate mapping window without changing the
main DVS window or the recording pipeline. It uses the accepted five-pose
four-camera calibration bundled in
`sensor_studio_v3_mapping/calibration/four_camera_joint.json`.

The primary `cis-to-dvs` route is:

```text
CIS left  -> dense remap -> DVS master native 320x320 grid
CIS right -> dense remap -> DVS slave  native 320x320 grid
```

The dense remap is precomputed once at startup. Each frame performs two
`cv2.remap` operations and overlays cleaned DVS events using DSEC-Detection
colours: pure red for OFF and pure blue for ON. There are no detection boxes,
labels, borders, or depth panels inside the mapping window.

For this vertically stacked rig, full same-side `R,t` is applied to a
fronto-parallel working plane. This compensates the roughly 22 mm vertical
CIS/DVS baseline that a rotation-only homography would ignore. The default
working distance is 0.55 m; tune it when the target distance changes.

The main DVS window remains 760x520 with two native 320x320 views. The mapping
window shows two 320x320 native results at 1.5x display zoom: 480x480 per side,
960x480 total. Display zoom does not change processing resolution.

Start the mapping variant:

```bash
# Fast dense CIS/RGB -> DVS mapping (working distance defaults to 0.55 m)
./start_sensor_studio_v3_mapping.sh \
  --mapping-direction cis-to-dvs

# Optional reverse DVS -> CIS-left depth-aware view
./start_sensor_studio_v3_mapping.sh \
  --mapping-direction dvs-to-cis
```

Useful mapping options:

```text
--mapping-direction off|cis-to-dvs|dvs-to-cis
--mapping-plane-depth-m 0.55   # 0 uses the far-field rotation-only approximation
--mapping-fps 25               # maximum worker rate; frames are dropped when busy
--mapping-min-depth-m 0.35     # dvs-to-cis only
--mapping-max-depth-m 5.0      # dvs-to-cis only
```

The mapping worker consumes the same preview frames as the main DVS window, so
the hot-pixel masks and 3x3 neighbor cleanup apply to both. It never modifies
recorded RAW. The fast `cis-to-dvs` route requires `cv2`; see
[`environment/requirements_mapping.txt`](environment/requirements_mapping.txt)
and the detailed
[`sensor_studio_v3_mapping/README.md`](sensor_studio_v3_mapping/README.md).

## Recorded hardware

- Host: Orange Pi 5B / RK3588S, `astri-desktop`, aarch64
- DVS: Prophesee GenX320, EVT21, 320x320
- CIS: UVC stereo camera, 2560x720 JPEG at 25 fps
- IMU: JY931 over CH341 serial, 115200 baud
- DVS event-rate control: disabled
- DVS preview backend: native C++ callback

## Capture sessions

### `2026-11-17_15-22-09`

Current retained baseline capture for this repository.

- Status: `complete`
- Synthetic: `false`
- DVS RAW: 5,746,637 events over 8.520 seconds
- CIS: 2,560x720 H.264, 25 fps, 214 recorded frames
- IMU: 2,125 samples for each of accel, gyro, and angle
- IMU reconnects during session: 0
- Recorded output size: approximately 54 MB

See [the session notes](2026-11-17_15-22-09/NOTES.md), `manifest.json`, and
`logs/session.log` for the complete recorded metadata.

The DVS manifest count matches the event count reported by
`metavision_file_info` for the recorded RAW stream. The launcher resets DVS
counters when recording starts so each manifest describes the recording
session.

### `2026-11-19_18-42-46`

First retained synchronized-recording validation capture from v2.

- Status: `complete`
- Synchronization window: `valid: true`
- DVS RAW: 3,214,456 events over 5.132713 seconds
- CIS: 2,560x720 H.264, 25 fps, 129 recorded and decoded frames
- IMU: 1,035 accel, 1,034 gyro, and 1,035 angle samples
- IMU reconnects: 0
- IMU timestamp gaps above 20 ms: 0
- Common window: approximately 4.633 seconds
- Output size: approximately 22 MB

See [the session notes](2026-11-19_18-42-46/NOTES.md),
`sync/window.json`, and `manifest.json` for synchronization and stream
details. This is the retained v2 synchronization validation capture. See
[the v1/v2 synchronization comparison](sensor_studio_v2/SYNC_COMPARISON.md)
for mechanism and measured-performance details.

### `2026-11-22_21-52-38`

First retained v3 dual-DVS unified-recording validation.

- Status: `complete`
- Synchronization window: `valid: true`
- DVS Slave: 1,875,546 decoded events over 5.077 seconds
- DVS Master: 1,502,336 decoded events over 5.070 seconds
- CIS: 2,560x720 H.264, 25 fps, 127 timestamp rows and 127 decoded frames
- IMU: 1,020 accel and 1,019 gyro/angle samples
- IMU reconnects: 0
- Common window: 4.551544 seconds, about 1.299 ms shorter than expected

The DVS devices use OpenEB hardware Master/Slave synchronization. CIS, IMU, and
the DVS pair are combined through the v2-style software-coordinated preroll and
common host-time window. See
[`sensor_studio_v3/README.md`](sensor_studio_v3/README.md) and the session
manifest for details.

### `2026-12-25_23-04-25`

Retained hardware capture for the v3 trailtest variant.

- Status: `complete`
- Hardware DVS `TRAIL 20 ms`: enabled and read back on both cameras
- DVS Master: 4,154,983 events over approximately 8.650 s
- DVS Slave: 4,996,653 events over approximately 8.660 s
- CIS: 2560x720 H.264 at 25 fps, 217 recorded frames
- IMU: 1,736 written samples for each of accel, gyro, and angle
- Common synchronization window: valid, approximately 8.134 s
- Recorded output size: approximately 85 MB

The capture retains the two original RAW streams plus CIS, IMU, clock anchors,
and common-window metadata. The current trailtest preview applies per-camera
hot-pixel masks from covered-lens capture `2026-12-26_00-12-18` and a 3x3
neighbor filter without rewriting recorded RAW. See
[the session notes](2026-12-25_23-04-25/NOTES.md) and the
[trailtest README](sensor_studio_v3_trailtest/README.md).

### OpenEB event-tool compatibility analysis

[`openeb_events_analysis_2026-11-17_15-22-09/`](openeb_events_analysis_2026-11-17_15-22-09/)
validates the DVS output from the current capture with OpenEB 5.2.0
(`6b132be062c18828466846de91f8de95bbf73284`).

- The complete RAW file is recognized as EVT21, GenX320MP, 320x320.
- OpenEB decoded all 5,746,637 CD events over 8.520 seconds.
- RAW cutting, CSV/HDF5/DAT conversion, event video generation, and
  Diff/Histo event-frame generation all completed successfully.
- The derived 0-1 second sample contains 163,055 CD events and is used to
  demonstrate every supported output path.

Commands, logs, checksums, representative images, and converted outputs are
documented in the
[analysis README](openeb_events_analysis_2026-11-17_15-22-09/README.md).

## Versioning

`main` contains the currently accepted runnable baseline for this RK3588
module. Experimental changes should use independent `experiment/...` branches
and are merged only after the relevant hardware capture succeeds. Existing
pushed history and branches are not force-rewritten or deleted.

The accepted naming convention uses descriptive suffixes such as
`_trailtest` or `_noisefix`, because dots are not valid in Python package
module names. `v3.1` is therefore not used as a package directory suffix.

Large capture files are committed directly while they remain below GitHub's
per-file limit. Future sessions may use Git LFS or GitHub Releases if the
archive grows beyond practical Git repository limits.
