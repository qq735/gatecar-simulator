def setup(host):
    def score(sim, state):
        state['plugin_score'] = {'passed': len(sim.gate_passes), 'penalty': sim.penalty_seconds}
        return state

    def penalty(sim, result):
        if sim.cfg['course'] == 'custom' and sim.boundary_exits:
            result['penalty_seconds'] = max(result['penalty_seconds'], sim.boundary_exits * 5)
        return result

    def layout(sim, data):
        if not any(obj['id'] == 'training-bump' for obj in data['objects']):
            data['objects'].append(dict(id='training-bump', type='bump', x=.6, y=2., radius=.125, height=.015))
        return data

    host.filter('map', layout)
    host.filter('rules', penalty)
    host.filter('snapshot', score)

    host.command('score', '查看比赛评分', lambda sim, args: sim.snapshot().get('plugin_score', {}))
