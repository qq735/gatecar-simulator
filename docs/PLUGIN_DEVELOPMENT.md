# 插件开发指南

新的带依赖与作用域的服务插件见 [V2 微内核指南](PLUGIN_KERNEL.md)。本页保留 V1 接口说明。

## 创建与安装

运行 `python tools/create_plugin.py my-plugin work/plugins` 生成清单、Python 入口和隔离 HTML 面板。
在插件市场的“本机插件目录或文件路径”中检查生成的目录并安装，然后明确点击启用。
安装复制检查时的快照；修改源目录后需要重新安装。修改安装目录后可点“重新加载”。
重载会先清理旧注册，再执行新入口，失败时保持停用并显示错误；不会恢复旧版本的 Python 代码。

## 清单与兼容性

```json
{
  "schema": "gatecar.plugin.v1",
  "id": "my-plugin",
  "name": "我的插件",
  "version": "1.0.0",
  "entry": "entry.py",
  "requires": {
    "host": ">=1.2",
    "engines": ["differential", "front_steer"],
    "capabilities": ["track", "map", "course", "route"]
  }
}
```

省略 engines 表示不限制车型；capabilities 中的每项必须在宿主能力表中为 true。
宿主在导入入口前检查兼容性。`host.require('engine:capabilities')` 返回当前能力，
其中 active_engine 为当前车型，magnetic 只在舵机车型为 true。
切换车型会停用不兼容插件，切回后需手动启用；停用原因保留到重启后的市场界面。
市场索引条目也可添加 engines 数组，用于发现页车型筛选；入口清单才是运行时检查依据。

## API 与示例

入口为 `setup(host)`，可选 `teardown(host)`。`host.cleanup(fn)` 注册清理函数。
`provide(name,value)` 默认拒绝同名能力；`replace=True` 是显式覆盖，禁用时按相反顺序还原。
跨插件覆盖按注册顺序生效；先停用被覆盖的插件也不会复活其能力，推荐使用带插件 ID 的能力名称。

| API | 用途 | 完整示例 |
| --- | --- | --- |
| command / panel / theme / vehicle | 命令、隔离面板、颜色主题、GLB | `examples/plugins/appearance-kit` |
| filter | 修改配置、相机、传感器、控制、规则等 | `examples/plugins/sensor-fault-kit` |
| map / course | 可加载地图、两种车型道路过滤 | `examples/plugins/scene-course`、`examples/plugins/course-filter` |
| on / emit | 仿真事件 | `examples/plugins/analysis-kit` |
| provide / require | 发布与查询宿主能力 | `examples/plugins/vehicle-control-kit` |

面板在限制 CSP 的 iframe 内运行，不能直接访问宿主页。
`host.log(message)` 及过滤器/事件错误可在市场“已安装 → 插件日志与错误”查看，保留最近 200 条。

## 场地契约

两种车型均能载入 V1 白道 track 和 V1 场景 map。
仿真台“插件模块”可载入已安装场地，点击“恢复内置场地”清除选择；启用中的场地过滤器仍然生效。
track 的点列定义闭合中心线及道路宽度。map 的门顺序生成演示中心线，
门柱、圆柱和场边进入碰撞检查；这条自动生成的白道只是适配路线，不是实测赛道。
grid / bump 目前仅保留场景元数据，不提供栅格视觉或颠簸动力学。

重置时按以下顺序过滤：

1. map：完整的米制 Track 数据（title、room、route、road_width_m、features、start 等）。
2. course：同一 Track 数据，可修改道路多边形 `road.polygons` 和场景元素。
3. route：`{"points": [[x,y],...], "closed": true}`。当前适配器要求闭合路线，长度不超过 5 km，最多 200000 个采样点。

返回 None 保留输入；抛异常会记录错误并沿用上一阶段输入。返回无效几何会拒绝重置并保留旧场地。
若用户控制器自身复位抛错，其进程可能已经退出，仿真会停止并提示重新导入，不继续使用可能不一致的内部状态。
只改 route 且希望重建白道时，course 过滤器应删除已有 `road`，以便从中心线生成道路。
场景真值仍不传入用户控制器；运动插件不能清除碰撞状态。

```python
def setup(host):
    def wider(sim, course):
        course.pop('road', None)
        course['road_width_m'] = 0.5
        return course
    host.filter('course', wider)
```

## 本地宿主与测试

```python
from pathlib import Path
from gatecar_plugins.plugin_host import PluginHost

host = PluginHost(Path('work/plugins'), capabilities={
    'engine:capabilities': {'active_engine': 'differential', 'track': True}})
try:
    assert host.enable('my-plugin'), host.list()
    assert 'command:my-plugin/status' in host.provides()
finally:
    host.close()
```

运行 `python -m pytest tests/plugins -q` 验证宿主、事务安装及两种车型。

## 信任与分发

Python 插件在宿主进程执行，权限/能力声明不限制 Python 对文件、网络或进程的访问。
可选 `permissions` 数组限制通过 PluginContext 调用的 API：provide、filter、command、panel、vehicle、theme、require、override、events。
省略时保留旧插件行为，空数组拒绝这些 API；日志和清理始终可用。
含未知旧版权限名的声明保留兼容行为，整份声明仅作提示，市场显示警告；迁移到上述名称后才启用 API 检查。
该检查帮助发现误用，Python 代码可以绕过它，不能作为恶意代码隔离。
用户 C/C++ 控制器的子进程超时隔离也不是安全沙箱。仅启用信任的代码。
市场固定提交可追溯来源，但不等于发布者签名；目前没有签名信任根、社区评分服务或操作系统沙箱。
这些能力需要单独的宿主协议/服务，不能由一个清单字段替代。
