# V2 应用装配

应用通过 JSON 配置选择 V2 包、服务提供者和参数。`gatecar_kernel` 继续只处理依赖、作用域与生命周期，不包含车型、HTTP 或 UI 概念。

## 运行官方组合

安装根目录 requirements.txt 后：

```sh
python start.py
python start.py --config examples/headless-differential.json
python start.py --config examples/headless-steering.json
python start.py --config examples/browser.json --serve
python desktop.py
```

浏览器组合打印实际本机地址；桌面组合需安装 requirements-desktop.txt。`python start.py --legacy` 和 `python desktop.py --legacy` 保留原完整应用入口，用于旧自动化与兼容排查。

最小组合 `python -S -m gatecar_plugins.assembly examples/headless-minimal.json` 只需标准库，不启动网络、窗口或原生车型。最小引擎仅用于验证装配，不代表车辆物理模型。

## 配置

`examples/` 提供最小、双原生无界面、浏览器及桌面配置。配置 schema 为 `gatecar.application.v1`：

| 字段 | 含义 |
|---|---|
| plugins | 相对配置文件的 V2 插件包目录；只执行显式列出的包 |
| providers | 服务名到提供者 ID；同名多实现须明确选择 |
| engine | 本次使用的 engine.* 服务 |
| session | dt_s、车型 config、原始 scene、services 选择及 execution 钩子服务列表 |
| run | 批量 ticks 与可选 command；省略 command 使用引擎配置的控制模式 |
| builtins | 显式选中的官方基础服务插件 |
| parameters | 按官方插件 ID 设置参数 |

路径以配置目录为基准。官方持久数据路径采用 `$DATA/`，解析到 app_paths.BUILD_ROOT，支持 GATECAR_DATA_HOME 和桌面 --data-dir；冻结 EXE 不向临时解包目录写项目数据。

`session.services` 可选择：

```json
{
  "scene": "scene.room",
  "processors": [{"service":"sensor.gyro-noise","parameters":{}}],
  "controller": {"service":"controller.shared","parameters":{}},
  "devices": []
}
```

这些服务的包必须同时列入 plugins。服务及描述符的车型、能力和参数要求仍会校验。原始设备使用 `sensor.device.*`，处理器继续使用现有 sensor.*；详见 [引擎契约](ENGINES.md)。

## 基础服务与替换

| 官方插件 ID | 发布服务 |
|---|---|
| gatecar.session | simulation.session@1.0.0 |
| gatecar.batch / scheduler.realtime | simulation.scheduler@1.0.0 |
| storage.file / storage.memory | storage.documents@1.0.0 |
| application.commands | application.commands@1.0.0 |
| application.telemetry | application.telemetry@1.0.0 |
| transport.http | transport.http@1.0.0 |
| host.desktop | host.desktop@1.0.0 |
| host.browser / host.desktop | application.host@1.0.0 |
| distribution.local | distribution.market@1.0.0 |
| updates.github | application.updates@1.0.0 |
| legacy.host | legacy.host@1.0.0 |
| ui.host | ui.host@1.0.0 |

会话、调度器、存储、通信、市场、更新都可由普通 V2 包发布同名服务，再由 providers 选择。新增实现无需修改内核或业务消费者。`tools/create_plugin.py --api v2 --kind engine/session/scheduler/device/ui/transport` 提供可运行起点。

持续运行入口只调用所选 `application.host.run()`，不判断 HTTP、浏览器或桌面类型；自定义宿主可以完全不加载网络和窗口。浏览器宿主默认打印地址，可通过其 open 参数选择打开系统浏览器。

会话公开契约位于 simulation_contracts.SessionPort；官方调度器通过 prepare_run/claim_driver/advance/finish_driver 协调单个推进者。通信不访问会话私有字段。V1 compatibility_call/read/maintenance 是可选能力，不支持时明确拒绝 V1 操作。

同名提供者的选择固定在作用域创建时。换存储或换同名提供者须停止应用并按新配置重建，符合本轮约定；不承诺运行中迁移状态。UI 可在预加载的不同 engine.* 服务和业务服务间暂停复位切换。为保守保证资源安全，默认会话声明对全部预加载业务候选的依赖，停用其中任何一个会停止并重建该会话；新增安装包需纳入配置后重启。

## 时间、错误与资源

- 原生固定步长 5 ms，非法步长在采样前拒绝。会话按 t 时刻采样、处理、调用控制器、校验输出，再推进至 t+dt；碰撞始终由引擎执行。
- batch 尽快推进；realtime 按单调墙钟节奏推进，不承诺硬实时。HTTP run 请求可与 pause 并发，前端不拥有仿真时钟。
- 执行链支持 input/sensors/controller/output/run/reset。改写和拒绝均留轨迹；接管仅替代控制器结果，不能接管最终校验或物理推进。`GET /api/diagnostics` 返回有界轨迹。
- 候选完成初始化与快照检查后才提交。准备失败保留旧实例并保持暂停；旧会话已处错误态时，失败复位不会解锁它。
- 清理失败保留待重试资源并报告 cleanup_errors；内核保留失败的 disposer 并提供 retry_cleanup，应用关闭时如仍有待清理资源会明确报错。不会把“新实例已提交、旧资源释放失败”伪装成候选未提交。
- HTTP 注册返回撤销函数；关停撤销路由、停调度、关闭监听和在途连接、等待工作线程。Windows 上不完整请求最多按三秒读取超时排空。遥测队列有界，慢消费者读取时带 gap 标记。

## UI、项目与回放

默认 UI 本身是 `ui-default` 包，分别贡献壳层、运行控制、3D/轨迹、状态/相机、回放、代码编辑、模块选择、分发/更新界面。替换 ui.shell 可换整页；V1 面板通过隔离 iframe 桥接。贡献带代际号，旧请求返回 UI_STALE_REGISTRATION；挂载器拥有并释放 DOM、监听器、订阅、计时器及图形资源。详见 [UI V2](UI_V2.md)。

项目、回放、市场源通过 storage.documents 读写。回放包含初始帧、每 10 tick 的状态/相机及终态，最多保留最近 2048 帧；这是有界的诊断记录，不是无损无限录制或跨版本状态恢复。旧完整回放格式仍可通过兼容入口使用。

默认分发插件提供本机包安装，默认更新插件沿用现有 GitHub Release 校验与安装策略；其他源和策略通过替换服务实现。安装与执行分开，不自动执行回放、项目或刚安装的代码。

## 验证

```sh
python -m pytest tests/plugins -q
python -m unittest discover -s threewheel -v
python tools/verify_assembled_desktop.py --output build/verification/desktop-composition.json
```

测试包括原生周期一致性、第三种引擎、提供者配置替换、资源失败恢复、HTTP 并发暂停/关闭、真实 Chromium 交互、UI 停用、存储重启恢复。桌面检查启动真实 WebView 后自动关闭。源码包和 EXE 构建脚本包含官方插件与配置资源。

浏览器验收环境通过 `python -m pip install -r requirements-dev.txt`、`python -m playwright install chromium` 准备；CI 安装 Chromium 系统依赖并保存验证截图，避免界面用例因缺包而被跳过。
