# Sensor Studio v3 Noise-Fix

独立的小版本封装，不修改原版 `sensor_studio_v3`。

启动：

```bash
cd /home/astri
./start_sensor_studio_v3_noisefix.sh
```

默认行为：

- DVS 启动时显式加载 `config/genx320mp_calibration_low_noise.bias`。
- 根据 RAW 中的序列号应用 `config/dvs_hot_pixels.json`，最多使用 GenX320 的
  16 个硬件数字事件掩码槽位。
- 录制开始时把两台相机实际生效的 bias 保存为 `dvs/master.bias` 和
  `dvs/slave.bias`。
- manifest 的 `config.dvs_noise_control` 和 `streams.dvs.substreams` 记录
  bias、掩码文件和实际掩码坐标。

热点掩码来自 `2026-12-25_18-57-28` 的完全遮光区间
`14.5–23.5 s`，每台相机选取事件数最高的 16 个固定像素。

可通过以下环境变量覆盖默认配置：

```bash
export SENSOR_STUDIO_DVS_BIAS_FILE=/path/to/profile.bias
export SENSOR_STUDIO_DVS_HOT_PIXELS_FILE=/path/to/hotpixels.json
```
