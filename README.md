# GateCar Simulator

智能车软件在环仿真，统一支持三轮差速与舵机转向 / 电磁门两种车型，提供 3D 赛道、Python / C / C++ 控制代码接入、插件市场、实车调试和发车回放。

当前采用配置装配的微内核与 V2 服务插件架构：车型引擎、会话与调度、存储、通信、UI、分发和更新均通过服务契约组合，已有 V1 命令、面板、主题和车模插件继续兼容。应用内可检查正式版本并下载更新；Windows EXE 支持退出安装、健康检查与失败回滚。

**配置装配入口**：车型引擎、运行会话、调度、存储、HTTP、桌面、分发、更新及 V2 界面贡献均可选择提供者。`python start.py` 启动浏览器组合，`python desktop.py` 启动桌面组合；默认界面提供两种车型、完整代码工作区、实车调试、发车回放和独立插件市场。无界面运行用 `python start.py --config examples/headless-differential.json`。配置、替换边界和验收见 [应用装配](docs/APP_ASSEMBLY.md)，旧版功能保留清单见 [功能验收](docs/FEATURE_PARITY.md)。

**当前版本：[v1.4.9](https://github.com/qq735/gatecar-simulator/releases/tag/v1.4.9)** · [下载 Windows EXE](https://github.com/qq735/gatecar-simulator/releases/latest/download/GateCar.exe) · [下载跨平台源码包](https://github.com/qq735/gatecar-simulator/releases/latest/download/gatecar-simulator.zip) · [版本说明](docs/RELEASE_NOTES.md)

**插件增量更新**　打开「插件管理 → 检查插件更新」，点击「检查更新包」。已有的代码插件会优先复用与目标版本一致的本地文件。确认时可查看下载量与复用量，也可选择「完整下载」。

三轮车「代码工作区」的文件列表、源码和编译日志可以分别滚动。点击「收起日志」可为源码腾出空间，再次编译有警告或错误时，日志会自动展开。

开放场地插件使用新的 [开放场地与电磁门任务契约](docs/OPEN_FIELDS.md)。工作台请求失联后会解锁操作，停止原因有明确提示。

[社区插件索引](https://github.com/chenlz125/gatecar-plugin-index)已开放投稿，可通过 Pull Request 提交自己的插件。安装、上传和版本更新步骤见下方“社区插件与投稿”。

![三轮车仿真与发车回放：3D 房间赛道、相机画面和行驶轨迹](docs/threewheel-preview.png)

## 下载与启动

### Windows：直接运行 EXE

1. 下载 [GateCar.exe](https://github.com/qq735/gatecar-simulator/releases/latest/download/GateCar.exe)，保存到可写目录后双击运行，无需另装 Python。
2. 桌面窗口需要 **Microsoft Edge WebView2 Runtime**；若提示缺少该组件，请先安装后再启动。
3. 在顶栏切换“三轮差速”或“四轮舵机 / 电磁门”。打开“插件市场”发现和安装插件，通过“插件管理”管理已安装插件，在“设置 → 应用更新”检查新版本。

本版已移除 `Start.cmd` 和 `Start-threewheel.cmd`，Windows 桌面入口为 `GateCar.exe`。

### Linux / macOS：源码启动

下载 [gatecar-simulator.zip](https://github.com/qq735/gatecar-simulator/releases/latest/download/gatecar-simulator.zip) 并解压，在项目目录执行以下命令。需要 64 位 Python 3.10 或更新版本，建议使用 3.12。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python start.py
```

浏览器打开终端打印的本机地址；默认由系统分配可用端口。Linux / macOS 使用源码包，本版未提供这两个平台的原生桌面安装包。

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

## 社区插件与投稿

社区插件目录由维护者审核收录，插件源码保存在各作者的公开 GitHub 仓库。用户通过索引浏览插件，作者通过 Pull Request 申请收录和更新版本。[打开索引仓库](https://github.com/chenlz125/gatecar-plugin-index)

### 添加索引与安装插件

1. 启动 GateCar，打开“插件市场 → 索引来源”。
2. 在“GitHub Raw 索引链接”中粘贴下面的地址，点击“添加索引”。

   ```text
   https://raw.githubusercontent.com/chenlz125/gatecar-plugin-index/main/index.json
   ```

3. 点击该来源的“浏览”，或在“发现插件”中浏览这个来源，搜索并选择插件版本，查看安装信息后确认安装。
4. 在“插件管理”查看安装结果，代码插件可按支持情况启用、停用或卸载。场地插件安装后，打开“仿真 → 插件模块”，点击对应的“载入场地”或“载入赛道”，再回到“运行与视图”操作。

目录已收录“穿针引线仿真插件”，提供三门训练场和离线地图编辑器，适用三轮差速与四轮舵机。已验证场地载入和步进，完整跑圈尚未验收，栅格地与矮丘当前保留场地元数据。[插件介绍与使用说明](https://github.com/chenlz125/gatecar-thread-the-needle)

直接安装作者仓库时，打开“插件市场 → 安装插件”，在“GitHub 插件仓库链接”填写仓库首页，点击“检查安装包”并确认安装。也可选择本地 ZIP 或本机插件目录。索引地址使用 `raw.githubusercontent.com/…/index.json`，插件安装地址使用 `github.com/账号/插件仓库`。

### 制作并上传自己的插件

1. 按对应契约准备插件，根目录放置 `gatecar-plugin.json`，同时提供入口代码或场地数据、所需资源、README 使用说明和许可证。代码插件的 ID、版本与索引条目保持一致。
2. 在本机通过“插件市场 → 安装插件”检查插件目录或 ZIP，实际验证安装、运行及停用后的资源清理，记录 GateCar 版本和适用车型。
3. 在自己的 GitHub 账号下创建公开插件仓库，把插件文件上传到仓库并提交。网页可通过“Add file → Upload files”上传；命令行也可使用 Git 提交。上传的是插件目录中的文件，确保仓库归档能识别插件清单。
4. 打开该版本的 GitHub 提交详情，复制完整的 40 位提交 SHA，供索引固定安装内容。

代码插件可从本体源码目录生成脚手架，再按文档开发。下面的命令分别生成 V1 扩展和 V2 服务模板。

```sh
python tools/create_plugin.py my-plugin work/plugins
python tools/create_plugin.py my-service work/plugins --api v2
```

接口、依赖声明、生命周期和配置接入方式见 [V1 插件开发指南](docs/PLUGIN_DEVELOPMENT.md)及 [V2 微内核与插件指南](docs/PLUGIN_KERNEL.md)。

### 提交到社区目录

1. 打开索引仓库并点击“Fork”，在自己的副本中编辑 `index.json`。
2. 在 `plugins` 数组加入自己的条目，填写 ID、名称、类型、功能介绍、适用车型和版本来源。代码插件使用 `code`，地图使用 `map`，白道赛道使用 `track`。
3. 在 `versions` 中填写版本号、公开插件仓库首页、完整提交 SHA 和兼容要求，例如 `requires_host` 为 `>=1.4.3`。
4. 从自己的副本发起 Pull Request，目标为 `chenlz125/gatecar-plugin-index` 的 `main`，按模板说明功能、许可证、安装方法、测试结果和资源使用情况。
5. 自动检查验证索引格式、重复 ID、版本号、仓库公开性和提交是否存在。维护者再检查插件内容及安装情况，通过后合并；用户重新浏览该来源即可看到插件。

完整 JSON 示例、字段限制和投稿要求以索引仓库的说明为准。[投稿说明与条目示例](https://github.com/chenlz125/gatecar-plugin-index/blob/main/CONTRIBUTING.md) · [提交 Pull Request](https://github.com/chenlz125/gatecar-plugin-index/pulls)

### 发布新版与反馈问题

作者发布新版时，先上传代码并完成测试，再向索引提交 PR，在原插件的 `versions` 中新增版本和对应提交 SHA。保留旧版本记录；每个版本固定到审核过的提交。用户在“插件管理”中点击“检查插件更新”，查看可用版本并确认更新。

索引的格式检查和收录问题可在索引仓库提交 Issue；插件功能问题可到对应作者的仓库反馈。本体的“设置 → 应用更新”用于更新 GateCar 程序，插件版本通过“插件管理”检查。[索引问题反馈](https://github.com/chenlz125/gatecar-plugin-index/issues)

## v1.4.0 插件化架构

启动入口加载 JSON 配置，由装配器选择插件包、服务提供者与参数。桌面版、浏览器版和无界面版使用同一微内核，通过不同插件组合产生。

![GateCar v1.4.0 配置装配与服务插件架构](docs/architecture-v1.4.0.png)

<details>
<summary>查看 Mermaid 结构图源码</summary>

```mermaid
flowchart TB
    CONFIG["应用配置 JSON<br/>plugins / providers / parameters"] --> ASSEMBLY["应用装配器<br/>gatecar_plugins/assembly.py"]
    ASSEMBLY --> KERNEL["微内核 gatecar_kernel<br/>服务注册 · 依赖 · 作用域 · 生命周期"]
    ASSEMBLY --> PLUGINS["按配置注册与启用 V2 服务插件"]
    PLUGINS --> HOST["宿主、通信与界面<br/>application.host / transport.http<br/>ui.host / ui.shell / ui.panel.*"]
    PLUGINS --> SIM["调度与运行会话<br/>simulation.scheduler<br/>simulation.session"]
    PLUGINS --> BASE["基础服务<br/>application.commands / application.telemetry<br/>storage.documents / distribution.market<br/>application.updates"]
    SIM --> ENGINE["完整车型引擎 engine.*<br/>官方差速 · 官方舵机 · 第三方实现"]
    SIM --> BUSINESS["场地、设备与算法<br/>scene.* / sensor.device.*<br/>sensor.* / controller.*"]
    ENGINE --> NATIVE["官方引擎的原生实现<br/>threewheel/ · simulation.py<br/>native_core.py / core_bridge.c"]
```

</details>

图中展示装配关系。所有服务统一注册到微内核，由内核管理依赖、作用域与资源清理；内核本身不依赖仿真、HTTP、窗口或 UI 实现。

| 模块 | 当前职责 |
| --- | --- |
| `gatecar_kernel/` | 通用服务注册、版本与依赖检查、作用域、启停联动和失败清理重试 |
| `gatecar_plugins/assembly.py`、`simulation_contracts.py` | 读取配置、选择服务提供者，定义引擎、会话和应用宿主的公开契约 |
| `gatecar_plugins/session.py`、`execution.py` | 单周期编排、批量/墙钟调度、执行链改写与拒绝、控制器接管和调用轨迹 |
| `gatecar_plugins/engines/`、`integrations/` | 官方车型引擎插件与原生实现适配，连接场地、传感器设备、处理器和控制器服务 |
| `threewheel/`、根目录 `simulation.py` 等 | 保留两种官方车型各自的动力学、原生采样、碰撞和计算后端；由引擎插件封装 |
| `gatecar_plugins/builtin_services.py`、`services.py`、`application_commands.py`、`transport.py` | 可配置的宿主、存储、命令、遥测、HTTP、分发与更新服务；更新安装实现位于 `gatecar_updates/` |
| `gatecar_plugins/ui.py`、`gatecar_plugins/web/`、`examples/plugins/ui-default/` | V2 UI 宿主、前端挂载与卸载、壳层、面板、编辑器及回放贡献；V1 扩展通过兼容桥接接入 |
| `examples/*.json`、`examples/plugins/`、`tools/create_plugin.py` | 官方组合配置、可替换插件示例及开发脚手架 |

**运行周期**：调度器驱动会话，按“原生采样 → 传感器处理链 → 控制器调用 → 输出校验 → 动力学推进与碰撞”执行。原生车型使用 5 ms 固定步长；前端和通信层通过命令服务操作会话，不拥有仿真时钟。执行链可改写、拒绝或接管控制器结果，最终输出校验与碰撞约束仍由引擎执行。

**替换与卸载**：替换某层时，通过插件发布相同服务契约，再由配置选择提供者。同名提供者及存储变更须停止应用后重建；预加载的不同车型和业务服务可暂停、复位后切换。线程、进程、连接、路由、文件句柄及 UI 注册由所属插件或宿主登记清理，清理失败保留并报告待重试资源。

| 官方组合 | 配置与入口 |
| --- | --- |
| 浏览器版 | `examples/browser.json`，默认 `python start.py` |
| 桌面版 | `examples/desktop.json`，默认 `python desktop.py` 或 `GateCar.exe` |
| 无界面批量版 | `examples/headless-differential.json` / `headless-steering.json`，使用 `python start.py --config <配置路径>` |
| 最小第三方引擎示例 | `examples/headless-minimal.json`，验证新增引擎无需修改会话与调度器 |

配置字段、服务替换及验收见 [应用装配](docs/APP_ASSEMBLY.md)，接口细节见 [引擎与会话契约](docs/ENGINES.md)、[V2 界面贡献](docs/UI_V2.md) 和 [微内核指南](docs/PLUGIN_KERNEL.md)。

## 插件范围

V1 使用 `gatecar.plugin.v1`，保留已有扩展 API；V2 使用 `gatecar.plugin.v2`，通过 `provides` / `inject` 声明服务和依赖。V2 的作用域用于服务可见性隔离，生命周期负责依赖启停与已登记资源的清理。

| 范围 | 当前支持 | 开发说明 |
| --- | --- | --- |
| V1 通用扩展 | 命令、面板、主题、GLB 车辆外观、事件，以及配置/相机/传感器/控制等过滤器 | [插件开发指南](docs/PLUGIN_DEVELOPMENT.md) |
| V2 通用服务 | 服务提供与注入、版本检查、作用域、依赖联动停用/恢复及重载 | [微内核指南](docs/PLUGIN_KERNEL.md) |
| V2 场地服务 `scene.*` | 两种车型加载场地、兼容检查、停用恢复；保留已有 track/map 包与 map/course/route 过滤接入 | [场地插件](docs/SCENE_PLUGINS.md) |
| V2 传感器处理器 `sensor.*` | 相机延迟/丢帧、陀螺仪偏置/噪声，可排序的处理链、诊断和回放元数据 | [传感器插件](docs/SENSOR_PLUGINS.md) |
| V2 控制器 `controller.*` | Python 算法与 C/C++ 工作区、数值参数、车型/能力检查、失败回滚、重载清理和来源记录 | [控制器插件](docs/CONTROLLER_PLUGINS.md) |
| 安装与分发 | ZIP、GitHub 仓库和本机目录安装；安装与启用分开管理 | [统一 APP](docs/UNIFIED_APP.md) |

场地、传感器与控制器可组合，是否适用于某车型取决于插件声明及实际使用的能力。三轮差速与原版舵机转向保留各自原生接口，不会互相伪造磁传感器或驱动能力。场地、处理链和控制器的当前选择属于会话；插件启用状态持久化。应用或重载这些能力会暂停、复位仿真，不提供运行中车辆状态的无缝迁移。

车型引擎、运行会话、调度、存储、HTTP、桌面宿主、更新及 V2 界面贡献现可通过插件和配置装配；服务契约、默认组合和替换边界见 [应用装配](docs/APP_ASSEMBLY.md)。插件入口属于可信本机代码，控制器子进程用于超时及故障隔离，不是 OS 安全沙箱。

[应用更新](docs/APP_UPDATES.md)由可替换的 `application.updates` 服务提供；官方实现检查本 GitHub 仓库的正式 Release，下载后做 SHA-256 完整性校验。Windows 冻结 EXE 可确认退出并安装，保留数据根与旧 EXE 备份，健康检查失败时尝试回滚；源码版提供已校验下载，按升级指南迁移。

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

## 许可证

Copyright (c) 2026 GateCar Simulator contributors

GateCar Simulator 及其三轮工作区、SDK 和项目自有示例采用 [GNU GPL 第 3 版](LICENSE)（`GPL-3.0-only`）。第三方组件和用户导入的代码保留各自的权利及许可，详见 [NOTICE.md](NOTICE.md)。

获取某个发布版的完整源码和构建脚本，请在 [Releases](https://github.com/qq735/gatecar-simulator/releases) 中选择与可执行文件相同的标签，下载 GitHub 提供的 **Source code** 归档。已发布版本的许可以对应标签中的声明为准。
