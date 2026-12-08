# C/C++ 控制器接口

打开「编辑代码」，工作区会载入循迹示例。文件可为 C、C++ 或头文件。每次「编译并运行」都会从起点运行当前代码。编译日志可以定位到文件和行号，浏览器会保存编辑草稿。

默认示例从蓝色发车区低速直行，最多等 1.8 秒捕获白线。捕获后使用相机瞄点转向，失线时停车。环岛、断路和绕砖需要在自己的算法中处理。

## 入口与传感器

包含 `gatecar_api_v2.h`，并实现这两个入口函数。

```c
void gatecar_reset(void);
void gatecar_step(const GateCarInputV2 *input, GateCarOutputV2 *output);
```

`gatecar_reset` 可重置滤波器、上次瞄点和其他静态变量。`gatecar_step` 每 5 ms 调用一次。188 × 120 灰度相机每 20 ms 交付一帧。`frame_new` 为 1 时处理 `camera_gray`，两帧之间可以复用上次识别结果。图像按行排列，原点在左上。编码器 `wheel_l` 和 `wheel_r` 为当前 5 ms 内的计数，`gyro_z_deg_s` 左转为正。

当前场地没有电磁传感器模型，`adc_l`、`adc_r`、`gap_hint` 为 0。`differential` 固定为 1。图像的 188 × 120 规格用于 C/C++ 工作区，原 Python 接口仍使用 80 × 60。

## 驱动与图像

- 设置 `output->enabled = 1` 使能。用 `speed_m_s` 给中心速度，`yaw_rate_deg_s` 给横摆角速度，正值左转。
- 设置 `use_pwm = 1` 时，以 `left_pwm`、`right_pwm` 的 −10000～10000 指令驱动独立后轮。仿真以界面速度上限和车辆轮速上限约束输出。
- `fan` 为 0～1 的指令记录。`fault` 为非零时停止仿真。三轮差速只使用横摆角速度和左右轮指令。
- 包含 `gatecar_draw.h` 后，可用 `gatecar_draw_begin(input->camera_gray)` 创建 RGB 底图、用 `gatecar_draw_point` 或 `gatecar_draw_line` 标注，最后调用 `gatecar_draw_present()` 将当前处理结果显示到右侧。

工作区的代码在本机独立进程运行。请运行自己编写或信任的源码。
