def setup(host):
    host.command('history', '读取回放数据', lambda sim, args: {'rows': sim.history[-1200:], 'events': sim.events})
    host.command('export', '导出 CSV 数据', lambda sim, args: {'csv': sim.csv()})
    host.panel('replay', '波形与日志回放', 'panel.html')
