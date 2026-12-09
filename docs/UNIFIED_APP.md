# 统一 APP 与模块接入

开发版默认入口已改用 [V2 配置装配](APP_ASSEMBLY.md)；本页的完整旧应用接口通过 --legacy 保留。`integrations/unified.py` 现在是可注入兼容代理，原双车型实现移入官方插件 `gatecar_plugins/engines/legacy_app.py`；默认 HTTP 宿主为 `gatecar_plugins/transport.py`。

## 启动与车辆模型

根目录 `python start.py` 打开同一 APP。
左侧切换车辆模型会暂停并复位，保留已安装插件和编辑器草稿；已结束的运行记录在同一回放库中。
三轮模型保留原差速、碰撞和场地实现；原版保留舵机、电磁接收、多门判定及自己的场地。
两种模型的演示都读取已知路线，不代表实车控制算法验证。

## 模块边界

| 模块 | 负责的内容 |
| --- | --- |
| `gatecar_plugins/` | 独立插件宿主、声明解析、市场、下载、目录快照、安装事务和 HTTP 接口，不导入仿真引擎 |
| `integrations/unified.py` | 车型切换、原版接口适配、共用工作区/回放和插件能力边界 |
| `threewheel/differential.py` | 三轮差速与碰撞模型；可选插件桥，不改变单独使用时的行为 |
| `simulation.py` | 原版舵机与电磁模型 |
| `threewheel/server.py` | 单个本机 HTTP 服务和统一界面，插件路由委托给 PluginRuntime |
| `desktop.py` | 单个 EXE 的窗口与服务生命周期 |

其他 APP 接入时，实现 adapter 的 `native(handler)`、`view(sim)`、`load(sim,item)` 和 `capabilities`，
创建 `PluginRuntime(adapter, data_root, lock)`；先将请求交给 `handle`，在相应阶段调用 `apply/emit`，退出时 `close`。
多个 Runtime 使用独立的格式表、安装记录和启用状态。可通过 `engine:capabilities` 查询实际车型能力。

## 插件标准和能力范围

保持 `gatecar.plugin.v1`、`gatecar.scenario.v1`、`gatecar.track.v1`、`gatecar.archive.v1`、
`gatecar.market.v1` 的声明和安装格式；不转换成 npm 格式，也不自动安装任意 Python 依赖。
V1/V2 C SDK 头文件保持原样，统一 C/C++ 编辑器使用原有 V2 的 `differential` 字段区分车型。
原版导入的 Python/C 控制器继续使用 V1，三轮 Python 接口保持原样。

代码插件可使用命令、隔离面板、主题、GLB 外观、事件、格式解析器及现有宿主接口。
两个车型接入 map/course/route 及 config/camera/sensors/control/rules/snapshot/export 过滤；不把三轮输入伪造成磁传感器。
运动修正不能绕过碰撞检查。两种车型均能加载白道 track 和 map 场景包；map 按发车点和门顺序生成演示白道。
门柱、圆柱及场边进入碰撞检查；grid/bump 保留元数据，尚无栅格视觉及颠簸动力学。
使用 requires.engines / requires.capabilities 声明车型和能力要求；不兼容插件在导入入口前被拒绝。
完整契约、脚手架、日志和重载见 [插件开发指南](PLUGIN_DEVELOPMENT.md)。依赖原项目特定模块或全局 override 的插件仍需自行适配。
代码插件和用户控制器只运行自己编写或信任的代码；进程超时隔离不构成安全沙箱。

## 大包安装

插件市场支持 ZIP 二进制上传、GitHub 仓库下载和本机目录/ZIP/声明文件。
二进制上传/下载分块落盘，检查生成快照，确认才安装；关闭确认、超时或退出后清理暂存。
大包复制在仿真锁外，原子替换与记录回滚在同一个锁内；更新后需手动重新启用代码插件。
默认不设旧的 32 MiB ZIP、128 MiB 解压、4000 条目及 32 个已安装包限制。

可通过以下环境变量设置本机配额（非负整数，0 表示不限制）：

- `GATECAR_PLUGIN_MAX_ARCHIVE_BYTES`
- `GATECAR_PLUGIN_MAX_EXTRACTED_BYTES`
- `GATECAR_PLUGIN_MAX_ARCHIVE_ENTRIES`
- `GATECAR_PLUGIN_MAX_INSTALLED`
- `GATECAR_PLUGIN_MAX_LEGACY_REQUEST_BYTES`：旧 JSON/base64 请求默认 64 MiB；大包使用二进制上传。

声明仍限制 64 KiB，track JSON 仍限制 4 MiB。这些是原格式约束。
ZIP 路径穿越、Windows 设备名、数据流及符号链接检查继续保留。

## Windows EXE

在 Windows 安装 Python 后执行：

```powershell
./tools/build_desktop.ps1
./dist/GateCar.exe
```

生成一个 `dist/GateCar.exe`，包含两个车型的资源、前端与 Python 运行时。
C/C++ 编译仍需本机 GCC/Clang，可用 `CC` 指定；EXE 不捆绑编译器。
桌面窗口依赖 Windows WebView2 Runtime。
GitHub Actions 的 “Windows desktop” 可手动构建并下载 EXE artifact。

EXE 的用户数据在旁边的 `GateCar-data/build/`；源码在仓库 `build/`。
插件默认在 `build/plugin-profile/`，回放在 `build/replays/`，编译输出也在 build 中。
`GATECAR_DATA_HOME` 或桌面 `--data-dir` 可切换数据根目录，`GATECAR_PLUGIN_HOME` 可单独指定插件目录。
源码和 EXE 使用同一个数据根目录即可共享安装记录；不会修改另一份本地插件工程。

```powershell
GateCar.exe --verify --verify-output verify.json
GateCar.exe --verify-window --verify-output window.json
```

第一条验证两个车型步进；第二条验证真实桌面窗口加载并自动关闭。
