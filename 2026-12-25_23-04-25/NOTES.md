# 2026-12-25_23-04-25: v3 trailtest capture

Hardware capture retained to demonstrate the `sensor_studio_v3_trailtest`
variant made with `start_sensor_studio_v3_trailtest.sh`.

## Capture configuration

- Session status: `complete`
- DVS trail filter: hardware `TRAIL`, threshold `20,000 us`
- DVS trail state readback: enabled on both master and slave
- DVS master serial: `2629600159`
- DVS slave serial: `2629600155`
- DVS event-rate limit (ERC): disabled
- DVS bias values: GenX320MP factory defaults
  (`bias_diff=51`, `bias_diff_on=25`, `bias_diff_off=28`, `bias_fo=34`,
  `bias_hpf=40`, `bias_refr=10`)
- CIS: 2560x720 H.264 at 25 fps
- IMU: JY931, 115200 baud

This capture was made before bias and preview-cleanup state were written into
the manifest. The camera bias values were verified separately through
`I_LL_Biases` readback after the capture and matched the GenX320MP factory
defaults above.

## Recorded streams

- DVS master RAW: 4,154,983 events over approximately 8.650 s
- DVS slave RAW: 4,996,653 events over approximately 8.660 s
- CIS: 217 recorded frames
- IMU: 1,736 written samples for each of accel, gyro, and angle
- Common synchronization window: valid, approximately 8.134 s
- Session directory size: approximately 85 MB

## Notes

- `dvs/master.raw` and `dvs/slave.raw` are retained unchanged.
- Hardware `TRAIL 20 ms` affects the received event stream and is therefore
  present in these RAW files.
- The dark-frame hot-pixel masks shipped in
  `sensor_studio_v3_trailtest/hot_pixel_masks/` were calibrated later from
  covered-lens capture `2026-12-26_00-12-18`, also with `TRAIL 20 ms`.
- The current trailtest preview applies those masks and a 3x3 spatial-neighbor
  filter for display only; offline rendering must request equivalent cleanup
  explicitly.
- Generated preview/conversion videos are intentionally not committed to keep
  this archived session focused on original synchronized sensor data and
  metadata.
