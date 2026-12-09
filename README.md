# GateCar Simulator

新增：[控制器插件](docs/CONTROLLER_PLUGINS.md) 与 [应用内正式版本更新](docs/APP_UPDATES.md)。场地、传感器、控制算法可组合，Windows 更新保留数据与旧 EXE 备份。

源码新增：[传感器处理插件](docs/SENSOR_PLUGINS.md)，支持相机延迟/丢帧和陀螺仪噪声、排序配置、诊断与回放元数据。

源码新增：[V2 场地插件开发与双车型加载](docs/SCENE_PLUGINS.md)，含完整示例、场地模板、兼容检查与停用恢复。

智能车软件在环仿真，统一支持三轮差速与舵机转向 / 电磁门两种车型，提供 3D 赛道、Python / C / C++ 控制代码接入、插件市场、实车调试和发车回放。

**当前正式版：[v1.3.0](https://github.com/qq735/gatecar-simulator/releases/tag/v1.3.0)** · [下载 Windows EXE](https://github.com/qq735/gatecar-simulator/releases/latest/download/GateCar.exe) · [下载跨平台源码包](https://github.com/qq735/gatecar-simulator/releases/latest/download/gatecar-simulator.zip) · [版本说明](docs/RELEASE_NOTES.md)

![三轮车仿真与发车回放：3D 房间赛道、相机画面和行驶轨迹](docs/threewheel-preview.png)

## 下载与启动

### Windows：直接运行 EXE

1. 下载 [GateCar.exe](https://github.com/qq735/gatecar-simulator/releases/latest/download/GateCar.exe)，保存到可写目录后双击运行，无需另装 Python。
2. 桌面窗口需要 **Microsoft Edge WebView2 Runtime**；若提示缺少该组件，请先安装后再启动。
3. 在左侧“运行方式 → 车辆模型”中切换“三轮版 · 差速驱动”或“原版 · 舵机转向 / 电磁门”。

本版已移除 `Start.cmd` 和 `Start-threewheel.cmd`，Windows 桌面入口为 `GateCar.exe`。

### Linux / macOS：源码启动

下载 [gatecar-simulator.zip](https://github.com/qq735/gatecar-simulator/releases/latest/download/gatecar-simulator.zip) 并解压，在项目目录执行以下命令。需要 64 位 Python 3.10 或更新版本，建议使用 3.12。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python start.py
```

浏览器打开同一 APP，默认地址为 `http://127.0.0.1:8890`；端口占用时自动尝试后续端口，以终端打印地址为准。Linux / macOS 使用源码包，本版未提供这两个平台的原生桌面安装包。

Windows 也可用源码启动：安装 Python 时勾选 **Add Python to PATH**，解压源码包后执行 `python start.py`。首次缺少依赖时，启动器会创建 `.venv` 并联网安装根目录 `requirements.txt` 中的依赖；后续使用本机依赖，前端不依赖在线 CDN。

### C/C++ 编译与文件校验

查看演示和运行 Python 控制器无需 C 编译器。**运行 C/C++ 工作区或原版内置参考 C 核心，需要本机 GCC / Clang；EXE 未捆绑编译器。**

- Windows：可安装 MSYS2，在 UCRT64 环境执行 `pacman -S mingw-w64-ucrt-x86_64-gcc`，将 `ucrt64/bin` 加入 PATH；也可通过环境变量 `CC` 指定编译器。
- Linux：安装 GCC/G++。
- macOS：安装 Xcode Command Line Tools，使用 Clang。

发布页中的 `.sha256` 是附件的 SHA256 校验文件，用于核对下载内容是否完整，无需运行。Windows 可在 PowerShell 执行 `Get-FileHash .\GateCar.exe -Algorithm SHA256`，与 `GateCar.exe.sha256` 中的值比较；两者应一致。

## 统一 APP

`python start.py` 和 `GateCar.exe` 均进入同一个界面。两种车型保留各自运动学、场地和控制逻辑，共用插件市场、C/C++ 工作区、实车调试及发车回放。切换车型会暂停并复位仿真，保留已安装插件和编辑器草稿。

| 功能 | 当前支持 |
| --- | --- |
| 车辆模型 | 三轮差速、原版舵机转向 / 电磁门 |
| 控制代码 | 统一 C/C++ 工作区使用 V2 SDK；原版 Python/C 导入保留 V1 SDK，三轮 Python 接口保持原样 |
| 插件 | V1 扩展插件与 V2 服务依赖插件，支持 ZIP、GitHub 下载及本机目录安装 |
| 场地插件 | 两种车型支持白道 track / map 场景及 map/course/route 过滤；map 自动生成演示路线 |
| 发车回放 | 相机画面、算法绘图与行驶轨迹沿同一时间轴查看 |

构建步骤、数据存储位置和完整插件兼容范围见 [统一 APP 与模块接入](docs/UNIFIED_APP.md)。三轮车型说明见 [三轮版说明](threewheel/README.md)，参与修改见 [参与开发](CONTRIBUTING.md)。

v1.3.0 包含 V2 服务插件与作用域微内核；契约、兼容范围和示例见 [微内核指南](docs/PLUGIN_KERNEL.md)。

## 原版模型和接口参考

以下控制器导入步骤、传感器接口和电磁门参数适用于原版模型；统一界面的 C/C++ 代码请使用工作区 V2 SDK。

蓝底白道的智能车控制仿真台，包含 30.331 m 房间赛道、11 处可切换电磁门、V11 车模、双线圈磁信号和 CSV 日志。

用户控制器读取传感器输入，在 5 ms 固定步长下输出车速、转向和负压指令。默认整圈演示使用理想路线，便于查看地图；测试代码时请选择用户代码模式。

原版完整说明见 [中文使用教程](docs/中文使用教程.md)，也可打开根目录 `使用教程.html`，离线查看 20 章教程、操作截图、接口单位、Keil 算法适配和报错排查。

### 导入自己的代码

1. 在左侧“导入自己的控制代码”下载 **Python示例** 或 **C示例包**。
2. 修改示例控制逻辑，保留接口函数。
3. 选择`.py`、`.c`、`.cpp`或源码`.zip`文件，界面显示导入文件和SHA256。
4. 导入成功后自动切换“用户导入代码”，点击“开始代码测试”。
5. 查看实际轨迹、磁信号、相机掩膜、故障提示，或导出CSV。

Python入口：

```python
def reset(config):
    return {}

def step(sensors, state):
    return {
        'speed_m_s': 0.7,
        'steer_deg': 1.7 * sensors['visual_error_deg'],
        'fan': 0.35,
        'enabled': bool(sensors['line_valid']),
    }
```

C/C++入口是`gatecar_reset()`和`gatecar_step()`，结构体及声明见[sdk/gatecar_api.h](sdk/gatecar_api.h)。多文件ZIP需要唯一的`controller.py`、`controller.c`或`controller.cpp`入口。其他源码与头文件可放在子目录。

**完整Keil/STM32/STC工程不能直接当作PC程序运行。** 将控制与图像算法提取到适配器，在PC端用传感器输入代替MCU寄存器、定时器和外设驱动。详细单位、接口和迁移步骤见[代码接入说明](docs/CODE_IMPORT.md)。示例仅提供基础循迹起点，未实现圆环、十字或磁引导。

代码在下载者的电脑上执行。独立进程用于限制卡死、异常和C崩溃影响，不是安全沙箱；只导入自己编写或信任的代码。

### 赛道和工况

- 11处门位：直道、左右圆环、S弯、回头弯、原直道、正十字出口、Ω弯、坡道出口、路障接近段、斜十字接近段。
- 可全部放门，也可选择单门并从门前1 m开始测试。
- 默认断口沿中心线长0.60 m，门宽0.60 m、高0.50 m，均为训练假设。
- 默认背景蓝色`#374373`、白色道路，支持黑白线图切换。
- 可调ADC噪声、接收延迟、相机中断、弱磁和急停等工况。
- 可显示磁场方向、切换俯视/跟车/自由视角，并下载道路净图。

房间总进深约4.987 m由用户手绘推算，右下短边暂按0.62 m对称。图纸不能代替现场尺寸复测。

### 四种控制方式

| 模式 | 输入与用途 |
|---|---|
| 用户导入代码 | 双线圈ADC、编码器、陀螺仪、延迟后的相机掩膜和简化视觉误差，输出由用户代码决定 |
| 内置参考C核心 | 编译包内`control_src`，测试已有状态机和保护逻辑 |
| 整圈路线演示 | 使用已知赛道路线，便于展示地图与车模，不能证明用户代码完成全圈 |
| 传感器参考 / 手动 | 简单对照或手动观察 |

用户接口不提供车辆真实X/Y、赛道进度、理想目标点或由场景标注的元素类别。用户可以使用80×60相机掩膜自行实现视觉处理，也可先用简化误差调试。

### 仿真覆盖范围

车辆采用平面自行车模型，包含舵机和电机一阶延迟。磁场采用矩形线圈分段Biot–Savart计算，接收侧是线圈轴投影、增益、噪声、延迟和ADC包络模型。

没有实测轮胎附着、悬架和气动负压模型，没有模拟实际LC谐振Q值、检波器响应、金属涡流或电调EMC。坡道主要显示升降与俯仰，路障未接入专门避障算法。内置参考C模式尚未运行完整`Image.c`等视觉补线链。

默认理想路线演示的峰值速度约2.16 m/s，整圈约20.335仿真秒，11门均经过。该结果仅适用于当前模型，不代表实车高速检测距离或用户代码成绩。用户代码模式保持真实的`counts_per_m`编码器映射；内置旧C模式保留历史倍率映射，比较标定时应使用1倍速度。

## 测试和发布

正式发布前在 Windows、Ubuntu、macOS 运行两种车型与插件测试，并构建和验证 Windows EXE。记录见 [发布工作流](https://github.com/qq735/gatecar-simulator/actions/workflows/release.yml)；软件在环结果不代表实车联调完成。

以下命令供仓库开发者运行（需安装 `requirements.txt` 和 pytest）：

```sh
python -m unittest discover -s tests -v
python -m pytest tests/plugins -q
python test_multigate.py
```

以上覆盖原版代码导入、异常与会话隔离、插件，以及地图、11 门、速度档位和固定步长回归。三轮车型测试在 `threewheel/` 中执行 `python -m unittest discover -v`。

原版浏览器验证需先启动对应服务，然后安装 `requirements-dev.txt` 并执行 `python browser_multigate_qa.py`。浏览器可通过环境变量 `GATECAR_BROWSER` 指定 Edge/Chrome 可执行文件。

源码 ZIP 包含运行源码、SDK、示例、地图、GLB、前端库、插件开发指南和 `tools/create_plugin.py` 脚手架；不含测试/发布工具、导入项目、日志、本机用户路径或编译库。Windows EXE 作为独立附件提供。仓库开发者可运行 `python tools/package_release.py` 生成源码包；桌面构建见 [统一 APP 与模块接入](docs/UNIFIED_APP.md)。

来源和许可证见 [NOTICE.md](NOTICE.md)。
