# 传感器处理插件（第三阶段）

本文描述处理器。开发版另有独立 `sensor.device.*` 采样源契约，见 [引擎与设备](ENGINES.md)，通过 [应用配置](APP_ASSEMBLY.md) 选择；两者不混为一种服务。

V2 服务可提供相机或陀螺仪处理器，模拟偏置、噪声、延迟及丢帧。两套车型继续使用原生运动、碰撞、采样与控制接口。
未选择处理链时保留旧路径；V1 camera/sensors 过滤器继续有效，执行一次后再交给 V2，已有原生噪声/延迟也会叠加。
测试单独插件效果时，请把原生噪声/延迟设为零。

## 使用

1. 在市场从本机目录安装 `examples/plugins/camera-delay` 和 `examples/plugins/gyro-noise` 并启用。
2. 打开“仿真 → 传感器处理链”，选择处理器、添加、设参数，可上移/下移调整顺序。独立 V1 页面在侧栏中显示处理链。
3. 点击“应用处理链并复位”。前端暂停步进，仿真回到理想演示模式；再选择用户算法、手动或原生参考模式运行。
4. “刷新传感器诊断”显示交付次数、实际延迟、采样/交付时间及错误。配置草稿需要点“应用”才生效。

场地与链的选择相互独立，链配置属于当前会话，重启需重新选择。插件启用状态仍持久化。
停用/删除/依赖停止会移除失效处理器；重载会替换实例并清空历史帧，然后复位。
重建失败时停止仿真并提示；原生复位失败后可移除链或修复插件再应用。

## 声明与实例

清单使用 `gatecar.plugin.v2`，提供唯一的 `sensor.<名称>@1.0.0` 服务：

```python
class Bias:
    def __init__(self, context):
        self.bias = context.parameters['bias_deg_s']
    def process(self, packet, now_s):
        if packet is not None:
            packet['value'] += self.bias
        return packet

def setup(ctx):
    ctx.provide('sensor.my-bias', {
        'schema': 'gatecar.sensor.processor.v1',
        'name': '陀螺仪偏置', 'sensor': 'gyro',
        'parameters': {'bias_deg_s': {'type': 'number', 'min': -100, 'max': 100, 'default': 1}},
        'create': Bias
    })
```

`requires` 可在清单或描述符声明车型与能力，载入时都会检查。仅支持 `camera`、`gyro`；不会在三轮车型上伪造磁传感器。
参数类型为 `number` 或 `integer`，必须声明有限的 min/max/default；未知参数、非有限数值或越界值会在复位前拒绝。

`create(context)` 每次复位创建新实例。context 提供 parameters、engine、sensor、seed 和独立的 `random.Random` 对象 rng。
必须使用实例字段保存队列和状态，使用 context.rng 产生噪声；不要把会话状态放进模块全局变量。
种子由仿真 seed 和唯一服务名经 SHA-256 派生；回放把派生 seed 以十进制字符串保存，避免 JavaScript 数值精度损失。
同一源码、Python/库版本、输入、参数和种子可重复；不承诺不同版本逐比特一致。

实例需要同步 `process(packet_or_none, now_s)`，可提供同步 `close()`。返回采样包或 None（当前无交付）。
同一传感器每 tick 推进链，None 也传给下游，以便延迟队列释放。不同传感器彼此独立，同一传感器按列表顺序串联；连续两个延迟处理器的延迟相加。
插件代码、工厂与清理都在受信本机进程运行，这不是安全沙箱，也不是 CPU 超时隔离。

## 采样包

```python
{
    'schema': 'gatecar.sensor.sample.v1',
    'sensor': 'gyro', 'engine': 'differential', 'unit': 'deg/s',
    'sample_id': 0, 'sampled_at_s': 0.0, 'delivered_at_s': 0.0,
    'valid': True, 'value': 1.5
}
```

时间为仿真秒。sampled_at_s 是原生采样时间，delivered_at_s 是本次进入处理器时的交付时间；宿主在处理器返回后更新为当前 tick。
插件只能改变 value/valid、延迟或丢弃采样，不能改变来源、编号、采样时间或相机尺寸，不能重复或倒序交付。
宿主为每一级保留最多 4096 个输入采样的来源记录，超出后再交付旧样本会报错；示例相机延迟最多 1000 ms。
相机原生采样为 20 ms，gyro 每 tick（5 ms）；原生延迟与插件延迟相加，插件延迟按下一个可交付 tick 向上量化。

gyro 的单位为 deg/s，正方向为向左转。camera 的 unit 为 gray8，value 包含：

```python
{'width': 80, 'height': 60, 'pixels': [0] * 4800,
 'line_valid': False, 'line_error': 0.0, 'gap_hint': False}
```

普通相机与原版使用 80×60，差速 C/C++ 工作区相机为 188×120；原版工作区在处理后按原有方式放大到 188×120。
line_error 沿用各原生引擎的视觉误差约定（差速归一化误差，原版角度），不要跨车型直接复用比例。
没有有效新帧时保留上次交付图像，frame_new=False；首次交付前图像为黑且无有效线。
gyro 当前无交付时保持上次值，首次为 0；诊断 fresh=False、age_s 可区分保持值。valid=False 的包不会更新控制器读数。

原有 Python/C 控制接口保留自己的字段与符号约定：原版旧 Python API 的 gyro 符号仍沿用旧约定，原版 C/C++ 工作区转换为向左正。
差速 Python 输入附加 sensor_samples 元数据；两种车型均可通过诊断接口读取规范元数据。
原版手动/磁参考控制可能在缺少相机和磁数据时按原生安全逻辑锁存停止；插件不会绕过该判定。

处理器异常、异步返回、错误尺寸、非有限数值或时间/编号违规会停止仿真，错误标明提供者、服务、传感器。
修复后重新应用或移除链可恢复。切换链/普通复位/重新导入控制器会清空队列与随机状态；失败的配置或控制器导入保留旧链。
工厂候选在原生复位成功后提交，失败候选逆序释放。close 应自行释放全部资源，不得依赖已卸载的插件 Context。

## 接口、回放与脚手架

- `GET /api/plugin-sensors`：候选、参数定义、选择顺序、交付统计和最近采样元数据（不含图像）。
- `POST /api/plugin-sensors/configure`：`{"chain":[{"service":"sensor.camera-delay","parameters":{"delay_ms":40,"dropout":0}}]}`；空数组关闭链。
- 本机同源访问限制与其他插件接口一致。
- 每次回放开始记录根 seed（config）、处理链顺序、插件/服务版本、完整参数和派生种子；元数据用于配置复现，不会自动执行回放中的插件代码。

```sh
python tools/create_plugin.py my-gyro /absolute/path/to/development --api v2 --kind sensor
```

生成器复用 gyro-noise 完整示例；camera-delay 提供队列、丢帧与清理范例。
本轮为源码功能，旧版 EXE 不自动获得这些能力。
