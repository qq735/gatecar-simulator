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
