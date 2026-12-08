# 参与开发

欢迎测试仿真、提交问题和改进控制算法。报告问题时，请带上仿真模式、地图、复现步骤和预期结果。碰撞相关问题请附场景、测试速度和碰撞报告。实车问题请注明芯片、波特率和 GC1 协议版本，可以附一小段脱敏的遥测 CSV。

## 提交改动

1. Fork 仓库，在自己的分支中修改。
2. 启动仿真，复现问题并验证改动。界面和模拟器启动方式见 [README](README.md)。
3. 提交 Pull Request 到 `main`，说明改动、运行的测试以及结果。碰撞或相机改动可以附截图。

Windows 上在仓库目录运行下面的命令。涉及 C/C++ 控制器的测试需要 GCC 或 Clang，实车串口模块的测试使用模拟数据源和串口替身。

```powershell
python -m pip install -r requirements.txt
python -m unittest discover -v
```

仿真用户代码接口见 [C/C++ 控制器接口](workspace-api.md)。实车的单位、串口协议与固件适配见 [实车调试与仿真标定](hardware-setup.md)。
