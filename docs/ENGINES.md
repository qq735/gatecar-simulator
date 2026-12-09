# V2 车型引擎与原生周期边界

`engine.*@1.0.0` 发布 `EngineDefinition`，沿用 `gatecar.plugin.v2`。内核不认识车型、相机、碰撞或线程。

官方包为 `examples/plugins/engine-differential`（`engine.differential`）和
`examples/plugins/engine-steering`（`engine.steering`）。它们分别绑定三轮差速与舵机/电磁门车型。
`engine-minimal` 是第三种最小一维边界运动示例，用于验证新增引擎无需修改会话、调度器或统一层。

```powershell
python -m gatecar_plugins.assembly examples/headless-differential.json
python -m gatecar_plugins.assembly examples/headless-steering.json
python -m gatecar_plugins.assembly examples/headless-minimal.json
```

## 引擎实例

- `reset(config, scene)`：初始化车型；`scene` 为空时使用官方原生场地，也可接收标准场地 data。
- `sample(now_s)`：在当前仿真时间采样，不推进运动；同一周期重复读取不重复采样或消耗随机数。
- `control(samples)`：官方兼容默认控制器。会话在未提供显式命令时调用它，保留演示、手动、Python、C/C++ 和原版参考控制模式。第三方引擎可以不提供此方法，使用外部控制服务或显式命令。
- `advance(dt_s, command)`：只提交执行器响应、动力学、原生碰撞与终态，不调用控制器。
- `snapshot()`：返回 JSON 状态，供 UI/诊断读取；其中 `terminal` 表示不可继续推进的终态。它不是可恢复检查点，也不提供给用户算法作为路线真值。
- `stop()`：停止运动；会话故障时可调用。
- `close()`：释放传感器源、处理器、控制器子进程与原生资源。重复关闭安全；失败清理资源保留引用以便重试，仍继续清理其余资源。

官方引擎只支持 0.005 秒固定步长。非法步长在推进前拒绝，不承诺可变步长或跨车型状态迁移。
`EngineDefinition.steps_s` 在创建时归一化为不可变元组；非正数、布尔、无穷、NaN 及不能有限表示的数值均拒绝。

`get_capabilities()` 返回引擎 ID、执行器字段、传感器通道、相机尺寸和碰撞/场地能力。
差速命令为左右轮 `left_speed_m_s`、`right_speed_m_s`、`enabled` 与可选 `fan`；
舵机显式命令为 `speed_m_s`、`steer_deg`、`enabled` 与可选 `fan`。
原有控制器内部的 PWM 输出由官方适配器转换与校验，不要求其他引擎实现原版 PWM 协议。

## 原生时序与兼容

两个原生模块现在均有 `sample_cycle()`、`control_cycle(inputs)` 和 `advance_cycle(output)`。
旧 `step()` 依次调用这些方法，原有 5 ms、相机 20 ms、延迟队列、随机采样、编码器和碰撞顺序保留。
原版 Python gyro 符号与标准处理包不同，仍由官方桥转换；三轮不会伪造电磁读数。

`integrations/unified.py` 只保留可注入工厂的兼容代理及延迟兼容导出，不再包含车型判断或碰撞实现。
旧应用行为实现位于 `gatecar_plugins/engines/legacy_app.py`，属于官方实现的兼容代码。
新配置应用直接依赖 `engine.*`、会话与调度服务；旧桌面入口仍可通过兼容代理运行原有插件与编辑器。

## 场地、处理器与控制器绑定

官方引擎可在候选初始化后调用 `bind_services(scope, selection)`，选择已有 V2 服务：

```json
{
  "scene": "scene.room",
  "processors": [{"service": "sensor.gyro-noise", "parameters": {"bias_deg_s": 1}}],
  "controller": {"service": "controller.shared", "parameters": {"speed_m_s": 0.2, "gain": 0}},
  "devices": [{"service": "sensor.device.my-gyro", "parameters": {}}]
}
```

配置装配将选中的服务作为会话插件依赖。提供者停用或重载时，旧会话随依赖关闭并重新创建；不在运行中修改旧实例。
绑定时复制已注入的服务目录元数据，步进过程中不查询内核，避免生命周期锁与会话锁顺序倒置。
桥接复用现有场地/处理器/控制器管理器，但不创建 HTTP、市场或更新服务。

配置中启用 `legacy.host` 时，旧 V1 宿主也是独立服务，不另建内核。它在第一个车型候选提供实际能力与应用适配器后才恢复已启用插件，避免启动时误判车型要求。官方引擎接入原有配置/相机/传感器/控制/规则过滤、事件、命令和隔离面板；碰撞与停止状态仍不可被规则过滤器清除。
V1 `require('app')` 使用稳定代理，成功重建会话后才切换到新实例；失败候选不会替换仍然有效的应用引用。
V1 面板继续使用限制性的 sandbox CSP。V1 命令与插件启停需由宿主按会话锁、旧宿主锁的顺序串行执行，兼容回调不具备 V2 的强作用域隔离。

## 传感器设备与处理器分离

原有 `sensor.*` 处理器仍是 `gatecar.sensor.processor.v1`，处理标准相机/gyro 包及延迟、噪声、丢帧。
新增源使用 **`sensor.device.*`**，描述符为：

```python
def setup(ctx):
    ctx.provide('sensor.device.my-gyro', {
        'schema': 'gatecar.sensor.device.v1',
        'name': '我的 gyro 设备',
        'parameters': {},
        'requires': {'engines': ['differential']},
        'create': Device
    })
```

`Device(context)` 接收 parameters、engine、派生 seed 和独立 rng。
实例实现 `sample(now_s, samples) -> dict` 与 `close()`；可替换或增加原生输入字段。
源在原生采集后、控制器输入前按配置顺序执行，每周期一次；状态只保存在实例中。
差速 gyro 输入字段为 `gyro_z_deg_s`，原版低层输入为 `gyro_z`，保留原版符号约定；需要按车型声明兼容性。
相机 `camera_gray` 是灰度整数列表，原版为 80×60；替换后的图像进入原版图像读取及后续处理。
设备输出必须为有限 JSON 对象；错误使会话进入故障状态。设备不是处理器，不能假设两种车型使用相同低层输入字段。

本机代码仍属于可信插件；服务作用域及子进程超时不构成操作系统安全沙箱。
