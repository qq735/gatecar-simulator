# V2 场地插件

源码版本支持同一场地在三轮差速 `differential` 与原版舵机 `front_steer` 中运行。
旧 V1 地图、白道包及 map/course/route 过滤器仍可使用。旧 EXE 不会自动获得新宿主功能。

## 从示例开始

在插件市场选择本机目录 `examples/plugins/scene-room`，确认安装，手动启用，再点“载入场地”。
启用仅提供候选场地；多个场地插件可以同时启用，由用户明确选择当前场地。
恢复内置场地、切换旧场地或停用提供者会清除当前选择。
选择属于当前会话，重启回内置场地；插件启用状态继续持久化。

生成模板到开发目录，再从市场安装：

```sh
python tools/create_plugin.py my-course /absolute/path/to/plugins --api v2 --kind scene
```

## 服务与数据契约

清单遵循 `gatecar.plugin.v2`，声明唯一服务名（例如 `scene.my-course`），服务版本 `1.0.0`。
服务值为 JSON 数据，不是回调或模拟器对象：

```python
def setup(ctx):
    ctx.provide('scene.my-course', {
        'schema': 'gatecar.scene.v1',
        'name': '我的场地',
        'requires': {'engines': ['differential', 'front_steer'], 'capabilities': ['track']},
        'optional_capabilities': [],
        'data': {
            'title': '我的场地', 'units': 'm', 'road_width_m': .6,
            'route': {'points': [[1,1],[4,1],[4,4],[1,4],[1,1]], 'closed': True},
            'room': {'vertices': [[0,0],[5,0],[5,5],[0,5]]},
            'start': {'x_m': 1.3, 'y_m': 1, 'yaw_deg': 0},
            'features': []
        }
    })
```

坐标为米，航向 0 沿世界 +x，正角向 +y。出生点 `yaw_deg` 为度，元素 `heading_rad` 为弧度。
路线必须闭合，长度 1 m 至 5 km，道宽 0.2–1.5 m。宿主采样稀疏路线后交给两套引擎。
`road.polygons` 可定义独立道路多边形（含孔洞），省略时按路线和道宽生成。
`room.vertices` 是碰撞边界，省略时按路线生成房间。

| features.kind | 字段与含义 |
|---|---|
| gate | id、centre、width_m、height_m、heading_rad；宿主生成门柱 |
| obstacle / brick | centre、radius_m 圆柱或 length_m/width_m 矩形、heading_rad |
| gap / break / interruption | 道路缺口，centre、length_m、width_m、heading_rad |
| zebra | 黑条，centre、heading_rad、count（1–256 整数）、strip_width_m、gap_m、strip_length_m |

门柱保留 id 为 `<gate-id>-post--1` 和 `<gate-id>-post-1`，不要手动重复声明。
原版保留电磁门感应与判门，三轮不伪造电磁数据。
相机共用世界坐标道路、障碍物和黑条分类，各车型保留自己的安装位置、灰度及原生参数。
障碍物与边界继续经过各自原生碰撞检查；这是平面几何碰撞，并非三维刚体模拟。

## 兼容、切换与恢复

清单与场地文档的 `requires` 都会检查。缺必要能力时显示原因并拒绝载入；
`optional_capabilities` 缺失只提示，不补造能力。当前场地不支持目标车型时拒绝切换并保留仿真，先恢复内置场地或另选场地。

选择时先检查能力和几何，再复位车辆，成功后提交选择；失败保留原场地与运行状态。
V1 过滤器依旧按 map → course → route 执行，最终数据统一用于显示、相机和碰撞。
停用、删除当前提供者、依赖联动停用或重载失败后自动复位到内置场地。
故障恢复这一次复位跳过 V1 过滤器和事件，避免失效过滤器阻止恢复；后续普通复位恢复 V1 行为。
恢复也会清除旧原版控制器覆盖配置。如果内置复位仍失败，停止仿真、清除失效服务选择并显示失败原因，保留静态几何供检查；点击“恢复内置场地”重试。
成功重载当前提供者会重新校验并载入新数据；修改服务对象不作为热更新协议，请显式重载。
通用 V2 插件启用与场地有效性分开：无效场地在候选列表显示原因，载入按钮不可用。

## 本机接口

- `GET /api/plugin-scenes`：候选、当前选择、恢复提示。
- `POST /api/plugin-scenes/select`：`{"service":"scene.my-course"}`。
- `POST /api/plugin-unload`：`{}`，恢复内置场地。
- 旧场地仍用 `POST /api/plugin-launch`。

接口沿用本机同源访问限制。内核 `Scope.services(prefix)` 供宿主枚举可见服务，遵守作用域遮蔽与冲突选择。
返回值是受信进程内引用，不属于诊断 HTTP 接口；Context 仍只允许读取已声明依赖。
代码插件本机执行，生命周期管理不是操作系统安全沙箱。
