def setup(host):
    host.theme('ocean', '海洋色', {'--teal': '#075d70', '--line': '#91bac5', '--muted': '#476975'})
    def reset(sim, args):
        return sim.reset(sim.cfg)
    host.command('reset', '插件复位', reset, shortcut='Alt+R')
