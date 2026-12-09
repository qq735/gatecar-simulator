# 控制器插件

控制器插件将算法源码、参数和车型要求打包成 V2 服务，算法实际在现有子进程执行。
旧 Python 导入、C/C++ 编辑器和原生控制模式继续可用。

## 使用与示例

在市场安装并启用 `examples/plugins/controller-shared`，回仿真台“控制器插件”，设置参数并点击“载入控制器并复位”，再点击开始。
`controller-differential`、`controller-steering` 分别声明单车型；`controller-shared` 共享视觉算法并按车型输出；
`controller-workspace` 是同一 C/C++ SDK 的双车型示例，需要本机 GCC/Clang。
这些是基础视觉示例，不保证任意赛道过关，不读取路线真值。

Python 描述符：

```python
def setup(ctx):
    ctx.provide('controller.example', {
        'schema': 'gatecar.controller.v1', 'name': '我的算法', 'language': 'python',
        'requires': {'engines': ['differential']},
        'parameters': {'speed': {'type': 'number', 'min': 0, 'max': 1, 'default': .2}},
        'source': '''def reset(config):
    return config['plugin_parameters']
def step(sensors, state):
    return {'left_speed_m_s': state['speed'], 'right_speed_m_s': state['speed'], 'enabled': True}
'''
    })
```

清单为 `gatecar.plugin.v2`，声明唯一 `controller.<名称>@1.0.0`。清单与描述符的 requires 都在构建前检查。
参数沿用 number/integer 的有限 min/max/default 定义，未知字段和越界值拒绝。
Python `reset(config)` 接收 `plugin_parameters` 和 `engine`；不提供 reset 时初始 state 为 `{}`。
每次成功复位创建新候选进程，原生复位成功后才提交并关闭旧进程。

C/C++ 使用 `language: 'workspace'` 和 `files: [{'path':'controller.c','text':'...'}]`，沿用工作区 API V2。
宿主生成 `gatecar_plugin_parameters.h`，参数成为 `GATECAR_PARAM_<大写名称>` 数值宏；插件不得覆盖根目录的这个文件。
共享 SDK 定义和构建检查继续有效，不接受预编译 DLL。

## 输入、输出与故障

输入仍是原有 Python/C SDK：相机与 gyro 已经过第三阶段处理链，原生与 V1 效果仍叠加。
相机延迟期间 frame_new=False，首次交付前图像黑；旧帧保持时控制器应按自己的安全策略处理。
原版旧 Python gyro 符号保留，C/C++ 工作区向左为正。算法拿不到宿主提供的路线真值。

差速 Python 输出左右轮速度；舵机 Python 输出速度和转角。C 工作区按 differential 字段选择输出方式。
输出必须有限：速度不超过当前电机上限，转角 ±35°，yaw_rate_deg_s ±720°/s，fan 0–1，PWM ±10000。
输出越界、工作进程崩溃或超时会关闭该进程并停车，错误包含提供者和服务名；不会绕过碰撞或原生停止判定。
进程超时隔离不是操作系统安全沙箱，只运行受信代码。现有步进/复位/启动超时沿用各原生执行器。

候选构建、编译或初始化失败时保留旧控制器、位置与时间；原有手动控制器自身复位失败仍按原有规则停机。
显式切换车型会重新检查兼容性；共享算法会构建目标车型执行器并释放原插件执行器。
切到其他车型的演示/手动模式时，不兼容算法在复位成功后清除；若明确请求在目标车型运行用户算法则拒绝不兼容切换，保留旧状态。
成功手动导入代码后解除插件选择；失败导入保留原插件。插件停用、删除或依赖停止时关闭进程并停车，回到待选择状态。
成功重载当前提供者会重建并复位，保留原运行模式；重载失败时停车并清除失效选择。
选择属于当前会话，不自动在重启后执行算法。选择仍在时切到演示/手动模式，运行模式以仿真台为准；再次选用户代码会复位插件执行器。

回放 metadata 记录 controller_plugin（提供者、版本、参数、源码摘要）、scene_plugin、sensor_pipeline 和 config（含 seed 和实际运行模式）。
旧 V1 场地的内容身份可通过已有 map_sha256 查询；不支持从回放自动执行代码。

## 接口与脚手架

- `GET /api/plugin-controllers`：候选、兼容原因、选择和版本元数据。
- `POST /api/plugin-controllers/select`：`{"service":"controller.shared","parameters":{"gain":1}}`。
- `POST /api/plugin-controllers/clear`：`{}`，停用当前插件控制器并停车。
- 接口统一受 PluginRuntime 的本机、Host、Origin、Sec-Fetch-Site 检查保护。

```sh
python tools/create_plugin.py my-control /absolute/path/to/development --api v2 --kind controller
```
