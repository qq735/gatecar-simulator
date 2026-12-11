# 来源与范围

- 仿真服务、地图、磁场和车辆模型、网页、用户代码SDK及示例由本项目整理和实现。
- 内置`control_src`是本项目的可移植控制逻辑快照。主车方案研究参考了[Lscyzq/HFK_STC32G144K](https://github.com/Lscyzq/HFK_STC32G144K)，参考提交为`6825bf1126439091bc6a39d0c59c1e01aaba79e3`，原项目作者Lscyzq。本包没有打包其完整Keil工程、逐飞驱动库或预编译LIB，不代表获得上游作者的验证或背书。
- Three.js及其GLTFLoader、OrbitControls、BufferGeometryUtils保留在`web/vendor`，MIT声明见`web/vendor/LICENSE_three.txt`。
- V11车模GLB来自本项目用户整理的61实例装配快照，只用于可视化。模型中商品外形为尺寸占位和布局参考，不代表器件制造商提供的精密模型。
- 房间地图参考用户提供的雁过留痕赛道元素并重新排布，新增电磁门位为训练假设，不是赛事官方图。
- 用户导入的代码归相应作者所有，本项目许可不改变用户代码及第三方素材的许可。
- 开放电磁门任务按卓晴公开的穿针引线任务细则与答疑重新实现，核对日期 2026-12-10；来源与训练假设见 docs/OPEN_FIELDS.md。未复制原文程序或媒体。独立的场地编辑器由 chenlz125/gatecar-thread-the-needle 提供，未捆绑在本体。
