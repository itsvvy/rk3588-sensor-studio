# Sensor Studio v3 trail-filter test variant

Independent dual-DVS unified preview and recording application for the RK3588
camera module. This local variant enables the sensor-side
`I_EventTrailFilterModule` in `TRAIL` mode with a 20 ms threshold by default.
The original `sensor_studio_v3` package is left unchanged.

The `_trailtest` suffix follows the repository's existing package naming
convention. A version-like `v3.1` is not used because dots are not valid in a
Python module/package name and would require an unrelated import rename.

## Hardware

- DVS master: `2629600159`
- DVS slave: `2629600155`
- CIS: stereo UVC stream, `2560x720 @ 25 fps`
- IMU: JY931 over CH341 serial, `115200` baud

The two DVS devices are configured and started as one hardware-synchronized
pair. CIS and IMU are joined through the software-coordinated session window.

## Start

```bash
cd /home/astri
./start_sensor_studio_v3_trailtest.sh
```

The UI shows the physical left-eye DVS master on the left and the physical
right-eye DVS slave on the right. Pressing SPACE starts one unified recording
session. Q or Escape stops all sources, writes the session metadata, and exits.

## Preview cleanup

The trailtest variant adds DVS preview-only noise cleanup:

1. Load the per-camera dark-frame hot-pixel mask from
   `sensor_studio_v3_trailtest/hot_pixel_masks/`.
2. Accumulate the last 20 ms of events for preview.
3. Discard masked hot pixels.
4. Keep only active pixels with at least one active neighbor in their 3x3
   neighborhood.

The masks were generated from covered-lens capture `2026-12-26_00-12-18`
under `TRAIL 20 ms`, using the >20 Hz threshold:

- master `2629600159`: 1,087 masked pixels
- slave `2629600155`: 1,272 masked pixels

The mask lookup may be overridden with `SENSOR_STUDIO_HOT_PIXEL_DIR`. Cleanup is
applied only to the preview in the native C++ frame builder (with a Python
fallback); recorded RAW data is not silently filtered by mask or neighbor
logic. Hardware `TRAIL` still affects the received event stream as before.

## Preview-only validation

This validates DVS hardware synchronization and activity from all sources
without starting a recording session:

```bash
./start_sensor_studio_v3_trailtest.sh \
  --headless \
  --preview-only-seconds 5 \
  --preview-report /tmp/sensor_studio_v3_preview.json
```

No RAW, MKV, or Zarr recording is created. The report checks:

- Both DVS roles were configured as slave/master.
- Both DVS streams applied the configured bias values and read them back.
- Both DVS previews loaded their per-camera hot-pixel mask when available.
- The slave was started before the master.
- Both DVS streams produced positive device timestamps and events.
- The latest DVS device timestamps agree within the configured tolerance.
- CIS produced decoded frames.
- IMU produced accel, gyro, and angle packets.

## Unified recording

```bash
./start_sensor_studio_v3_trailtest.sh
```

Or a short headless acceptance run:

```bash
./start_sensor_studio_v3_trailtest.sh \
  --headless \
  --auto-record-seconds 10 \
  --name dual-dvs-check
```

Output:

```text
<session>/
├── dvs/
│   ├── slave.raw
│   └── master.raw
├── cis/
│   ├── stereo.mkv
│   └── frames.csv
├── imu/imu.zarr
├── sync/
│   ├── clock_anchors.csv
│   └── window.json
├── logs/session.log
└── manifest.json
```

The manifest schema is version 3. `sync/window.json` reports `dvs_slave`,
`dvs_master`, `cis`, and `imu`.

The manifest records requested/applied bias values and preview cleanup state
for each DVS substream. Preview cleanup does not rewrite recorded RAW files.

## Synchronization semantics

- DVS-to-DVS: OpenEB hardware Master/Slave synchronization.
- DVS/CIS/IMU: software-coordinated preroll and a common host-time window.
- A recording is valid only when all four leaf streams cover the common window.

## Useful options

```text
--dvs-master-serial SERIAL
--dvs-slave-serial SERIAL
--dvs-sync-delay-seconds SECONDS
--dvs-event-rate EVENTS_PER_SECOND
--dvs-trail-filter trail|off
--dvs-trail-threshold-us MICROSECONDS
--dvs-bias-diff VALUE
--dvs-bias-diff-on VALUE
--dvs-bias-diff-off VALUE
--dvs-bias-fo VALUE
--dvs-bias-hpf VALUE
--dvs-bias-refr VALUE
--dvs-backend auto|native|python
--cis-device PATH
--cis-fps FPS
--imu-device PATH
--imu-baud BAUD
--sync-preroll-seconds SECONDS
--startup-timeout-seconds SECONDS
--preview-only-seconds SECONDS
--preview-report PATH
--headless
--auto-record-seconds SECONDS
```

## DVS bias defaults and manual overrides

The trailtest variant applies the GenX320MP factory defaults to both cameras:

```text
bias_diff=51
bias_diff_on=25
bias_diff_off=28
bias_fo=34
bias_hpf=40
bias_refr=10
```

Tune one bias at a time in small steps and compare both a covered-lens dark
recording and the same illuminated checkerboard scene:

- `bias_diff`: pixel operating point; normally leave at the default.
- `bias_diff_on/off`: increasing raises the contrast threshold. It produces
  fewer weak/noise events but also weakens genuine edges.
- `bias_fo`: decreasing suppresses fast flicker/noise but adds latency;
  increasing widens bandwidth and speeds up response.
- `bias_hpf`: increasing suppresses slower background changes/noise;
  decreasing retains more slow motion.
- `bias_refr`: decreasing lengthens dead time and reduces repeat events;
  increasing shortens dead time and allows faster response.

Example override; unspecified values remain at their defaults:

```bash
./start_sensor_studio_v3_trailtest.sh \
  --dvs-trail-threshold-us 20000 \
  --dvs-bias-fo 32 \
  --dvs-bias-hpf 42
```

## Retained trailtest capture

[`2026-12-25_23-04-25/`](../2026-12-25_23-04-25/) is the retained hardware
capture for this variant:

- status: `complete`
- DVS hardware `TRAIL 20 ms` enabled and read back by both cameras
- DVS master: 4,154,983 events, approximately 510,666 events/s
- DVS slave: 4,996,653 events, approximately 614,111 events/s
- CIS: 2560x720 H.264 at 25 fps, 217 recorded frames
- IMU: 1,736 written samples for each of accel, gyro, and angle
- common synchronization window: valid, approximately 8.134 s

This capture predates the manifest fields that explicitly record bias and
preview-cleanup state. The cameras were verified separately to be using the
GenX320MP factory default bias values listed above. The capture retains both
RAW streams and all synchronized CIS/IMU metadata for offline comparison.
