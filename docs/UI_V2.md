# V2 界面贡献与执行链

内核不导入 DOM、HTTP、回放或仿真；UIHost 与 ExecutionChain 是业务宿主。
默认组合的页面由 `examples/plugins/ui-default` 提供，可用配置选择另一个 `ui.shell` 提供者。
新的界面不要求固定回放时间轴；时间轴可作为独立 page/panel 插件订阅 `time.scrub`。
默认组合已提供独立贡献：运行控制、3D/轨迹视图、状态与相机、回放时间轴、
Python/C/C++ 控制器编辑器、车型/场地/传感器/控制器模块选择，以及市场/更新菜单。
这些贡献均通过已声明服务和命令 API 工作。默认 `ui.page.workbench` 提供完整原生工作台，
顶栏选择双车型，一级菜单划分仿真、代码、实车、完整回放、市场、管理与设置；
二级菜单选择标定、碰撞、市场来源等操作。高级贡献仍位于“设置 → 服务与执行链”，
诊断回放也可从“发车回放 → 诊断回放”打开。页面通过 `application.workbench` 的本机
端点使用同一个会话与调度器，前端轮询读取状态，连续仿真由后端调度器推进。
3D 面板复用原有 ThreeView、Three.js 模块和车模资源，按贡献代际提供资产，
卸载时释放 RAF、ResizeObserver、WebGL 几何、纹理、材质和事件监听。

## UI 服务

V2 插件提供 `ui.shell` 或 `ui.page.*`、`ui.panel.*`、`ui.menu.*`、`ui.editor.*`。
服务版本为 `1.0.0`，描述符 schema 为 `gatecar.ui.v1`。

```python
ctx.provide('ui.panel.example', {
    'schema': 'gatecar.ui.v1', 'kind': 'panel', 'title': '示例',
    'slot': 'panels', 'order': 10, 'entry': 'panel.js',
    'assets': {'panel.js': {'body': source, 'mime': 'text/javascript'}}
})
```

shell 提供 `html` 字符串。其他贡献提供 ES module 入口及内存资源表。
入口模块导出 `mount(context)`，可返回清理函数；可选导出 `unmount(context)`、
`on_sim_event(state)` 与 `on_time_scrub(time)`。这些可选钩子由 SDK 统一订阅和卸载。
page、panel、menu、editor 使用同一生命周期协议，只在挂载槽位和模块内容上不同。

context 提供 element、service、generation、AbortSignal，以及：

- `cleanup(fn)`：登记外部资源的同步释放函数，逆序清理。
- `subscribe(type, listener)`：订阅 state / time.scrub 等事件，卸载时取消。
- `listen(target, type, listener, options)`：登记并自动移除 DOM 监听器。
- `interval(fn, ms)`：创建并自动取消定时器。
- `command(name, payload)`：调用应用命令，附带贡献服务名与代际号。
- `get(path)`：读取状态、场地、插件能力、回放或市场数据，请求随卸载 Abort。
- `emit(type, payload)`：向宿主事件总线发送回放游标等事件。

插件仍是可信本机代码。绕过 SDK 自行创建的资源必须用 cleanup 登记；
宿主不能自动发现任意 JS 副作用。V1 面板通过原有 sandbox iframe 与 origin-null
消息协议挂接到 plugins 槽位，并保持只能调用所属插件命令的检查。

## 宿主集成

```python
host = UIHost(kernel.root, legacy=optional_v1_host)
ctx.cleanup(host.close)
ctx.provide('ui.host', host)
```

- `catalog()` 返回 revision、贡献列表和每项的 generation，不包含 HTML/资源正文。
- `shell()` 返回唯一已选择 shell 的 HTML；不同名称的多个 shell 会报歧义。
- `asset('/api/ui/assets/<service>/<generation>/<path>')` 返回 bytes、MIME。
- `assert_current(service, generation)` 验证面板请求，失效抛 `UIStaleError`，HTTP 应返回
  `409` 和 `code=UI_STALE_REGISTRATION`。
- `watch(callback)` 返回可关闭句柄；sync 后通知失效的旧 service/generation。
- 启停/重载后调用 `sync()`；catalog、asset、assert_current 也会自行 reconcile。

代际号在宿主生命周期内单调增加，停用后恢复也不复用旧号。
前端以服务名和代际号比对挂载实例；旧实例立即 Abort 并清理；异步 mount 完成后
仍检查代际，迟到的返回清理函数也会执行。shell 变更会释放整个 UI 并重新加载新壳。
这不是进程重启后的持久化代际协议；新页面需要重新读取 catalog。

前端 SDK 由 `/ui/v2-ui.js` 提供，默认 shell 调用 `boot()`。
默认宿主通过单一、不重叠的轮询读取 catalog 和状态；推送通信插件也可调用
`host.emit('state', value)` / `host.refresh(catalog)`，不需要改面板。
HTTP 应先校验命令正文 `_ui: {service,generation}`，再移除 `_ui` 并转交应用命令服务。

## 可控执行链

`ExecutionChain(scope)` 发现 `execution.*` 服务；描述符如下：

```python
from gatecar_plugins.execution import rewrite, reject, takeover
ctx.provide('execution.speed-limit', {
    'schema': 'gatecar.execution.hook.v1', 'stage': 'output', 'order': 20,
    'callback': lambda value, context: rewrite({**value, 'speed_m_s': min(value['speed_m_s'], .5)})
})
```

阶段限于 input、sensors、controller、output。按整数 order、服务名称稳定排序。
返回 None 表示通过；rewrite 改写数据；reject(reason) 拒绝并中止当前周期；
takeover(command) 仅能接管 controller 阶段，跳过本次默认控制器调用。
接管后仍执行 output 链、最终输出校验和引擎推进/碰撞；没有 physics/advance 接管点。
异常、非法返回与异步返回均停止执行，不能静默跳过约束。

`describe()` 返回最近 200 项调用轨迹（调用号、阶段、插件、动作、耗时、异常），
不记录传感器正文或控制器源码。插件停用/重载后 sync 会移除或替换回调引用。

会话应在取得自身执行锁之前调用 `chain.sync()`，再在锁内调用
`chain.apply(..., refresh=False)`。避免步进持有会话锁等待内核锁，而内核清理同时
持有内核锁等待会话关闭。消费链的会话应通过 V2 依赖声明保证生命周期顺序。

验证：`python -m pytest tests/plugins/test_ui_v2.py tests/plugins/test_execution.py -q`。
已安装 Python Playwright 与 Chromium 时，浏览器测试实际验证卸载后的 DOM、监听器、
事件订阅、定时器及异步挂载清理；截图写入 build/verification/。

组合验收：`python -m pytest tests/plugins/test_compositions.py -q`。
验证三种无界面引擎配置、浏览器/桌面宿主释放、真实 HTTP 的旧代际拒绝和壳层替换、
文件/内存存储配置替换，以及 Chromium 中原生差速车型运行 20 步、暂停、单步、复位和
动态面板卸载。浏览器还验证 3D 初始化、源码载入并运行、保存回放与时间轴浏览、
场地模块选择和分发源保存；更新检查和下载属于用户显式操作，验收不依赖外部网络。
桌面组合测试装配并清理桌面宿主，但不启动 WebView 窗口。
浏览器验收截图为 build/verification/composition-browser-*.png。
