# GateCar v1.4.5

修复 Windows 桌面版应用内更新后提示 `Failed to load Python DLL`、健康检查失败并回滚的问题。更新助手会让重新启动的 GateCar 独立解包运行时。此修复同时适用于更新成功后的启动和回滚启动。

**如果旧版更新时已报错**，等更新助手完成回滚并关闭 GateCar，然后从[本次发行](https://github.com/qq735/gatecar-simulator/releases/tag/v1.4.5)下载 `GateCar.exe`。将原安装目录中的旧 EXE 改名备份，再将下载的 EXE 放回原位置并打开。沿用同目录的 `GateCar-data` 即可继续使用现有插件、控制代码和回放。首次手动替换后，后续更新可使用「设置 → 应用更新」。

版本 1.4.4 引入的三列插件列表、代码工作区本地文件夹导入和开放场地能力均包含在此次发行中。
