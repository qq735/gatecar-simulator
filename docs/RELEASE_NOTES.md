# GateCar v1.4.0

应用现在通过 V2 插件和配置装配。桌面版、浏览器版及无界面批量运行共用同一内核；原完整应用保留为 `--legacy` 兼容入口。

## 新增与改进

- 两种官方车型引擎、独立运行会话及批量/墙钟调度器；新增车型不再修改统一层。
- 存储、HTTP、桌面宿主、命令/遥测、分发及更新服务可按配置选择提供者。
- V2 壳层、3D/轨迹、状态/相机、回放、Python/C/C++ 编辑器、模块选择及市场/更新贡献。
- 传感器设备源与处理器分离；执行链支持改写、拒绝、控制器接管及诊断，物理与碰撞约束保留。
- 插件卸载清理线程、连接、路由、设备、控制器进程与 UI 注册；失败清理可重试。
- 空执行链减少重复深拷贝，回放仅在录制步复制数据。本机手动静止、300 个 5 ms 步、三轮交替对照的中位耗时：差速 4.49→3.68 秒（降低约18%），舵机 5.26→4.39 秒（降低约16.6%）。状态及回放摘要一致；结果仅代表本机该场景，不是硬实时保证。
- 修复旧版内部升级到新宿主时的健康文件目录兼容，防止错误回滚。

## 下载与启动

- Windows：下载 `GateCar.exe` 后运行，需要 WebView2 Runtime。已有 v1.3.0 可在应用内检查、下载并确认退出安装；保留数据，健康检查失败会回滚。
- Linux/macOS：下载源码 ZIP，安装 requirements.txt 后执行 `python start.py`，打开终端打印的地址。
- 无界面：`python start.py --config examples/headless-differential.json`；舵机使用 headless-steering.json。
- 原完整界面：`python start.py --legacy` 或 `GateCar.exe --legacy`。旧格式回放可通过兼容入口查看。

同名提供者及存储替换采用停止后重建；不要求运行中状态迁移。默认新回放为有界诊断记录（最近2048帧）。源码版提供下载后手动升级；仅 Windows 冻结 EXE 支持退出安装。

完整配置及接口见 docs/APP_ASSEMBLY.md。插件与算法代码属于可信本机代码；作用域与超时隔离不是操作系统沙箱。

---

# GateCar v1.3.0

统一 APP 保留三轮差速与原版舵机电磁模型，共用插件市场、代码工作区与回放。
移除 Start.cmd 和 Start-threewheel.cmd；插件 V1 标准及 C SDK 保持不变。


## v1.3.0 新增

- 标准库插件微内核：声明式依赖、作用域、生命周期及 V1 兼容。
- 双车型场地服务、兼容检查、失败保留和停用恢复。
- 相机/gyro 传感器处理链、噪声/延迟/丢帧、排序、诊断及回放元数据。
- Python 与 C/C++ 控制器插件、参数/车型检查、候选替换、进程超时与输出校验。
- 应用内正式更新检查、下载校验/取消/重试；Windows 退出安装、旧 EXE 备份、启动健康检查与回滚。
- 完整示例、脚手架和开发指南。插件与算法代码仅运行受信代码，进程隔离不构成安全沙箱。

## 下载与启动

- Windows：下载 GateCar.exe，双击运行。桌面窗口需要 WebView2 Runtime。
- Linux / macOS：下载 gatecar-simulator.zip，解压后在项目目录执行以下命令，以浏览器运行同一 APP。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python start.py
```

Linux 使用 GCC/G++，macOS 使用 Xcode Command Line Tools 的 Clang，Windows 使用 GCC/Clang；仅运行演示和 Python 算法不需要 C 编译器。
Windows EXE 不能在 Linux/macOS 直接运行，这两个平台使用源码包；本版本不提供 Linux/macOS 原生桌面安装包。
发布流程在 Windows、Ubuntu、macOS 分别验证两种车型、插件与控制器测试后才上传附件。

插件 ZIP 支持大包和本机目录安装，原有声明格式不变。
V1 地图/白道与 V2 场地服务已接通双车型，保留 map/course/route 过滤器。

源码 ZIP 仅含版本控制中的运行源码、SDK、示例、地图、GLB、前端库及说明；不包含测试/发布工具、导入项目、日志、本机用户路径或编译库。EXE 作为单独附件提供。
