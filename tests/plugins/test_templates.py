import http.client
import json
import os
from pathlib import Path
import socket
from urllib.parse import urlsplit

import pytest

from gatecar_plugins.assembly import Application
from tools.create_plugin import create

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('kind', ['service','scene','sensor','controller','engine','device','session','scheduler','ui','transport'])
def test_generated_v2_templates_run_in_real_application(tmp_path, kind):
    identifier = 'template-'+kind
    package = create(identifier, tmp_path, api='v2', kind=kind)
    config = dict(schema='gatecar.application.v1', plugins=[str(package)], providers={},
                  engine='engine.minimal',run={'ticks':2,'command':{'speed_m_s':.2}})
    builtin = []
    if kind == 'engine':
        config['engine'] = 'engine.'+identifier
    else:
        config['plugins'].append(str(ROOT/'examples/plugins/engine-minimal'))
    if kind in ('scene','sensor','controller','device'):
        config['plugins'].remove(str(ROOT/'examples/plugins/engine-minimal'))
        config['plugins'].append(str(ROOT/'examples/plugins/engine-differential'))
        config['engine'] = 'engine.differential'
        config['run'] = {'ticks':4}
        selections = {
            'scene': {'scene':'scene.'+identifier},
            'sensor': {'processors':[{'service':'sensor.'+identifier}]},
            'controller': {'controller':{'service':'controller.'+identifier}},
            'device': {'devices':[{'service':'sensor.device.'+identifier}]},
        }
        config['session'] = {'services':selections[kind]}
    if kind in ('session','scheduler'):
        service = 'simulation.'+kind
        config['providers'][service] = identifier
    if kind == 'ui':
        builtin = ['ui.host']
    if kind == 'transport':
        builtin = ['storage.memory','application.telemetry','application.commands']
        config['providers']['transport.http'] = identifier
    config['builtins'] = builtin
    host = None
    with Application(config, tmp_path) as app:
        result = app.run()
        assert result['tick'] == config['run']['ticks']
        assert result['error'] == ''
        if kind == 'service':
            assert app.kernel.root.get('demo.'+identifier) == {'value':0}
        if kind == 'ui':
            assert 'Custom shell' in app.kernel.root.get('ui.host').shell()
        if kind == 'transport':
            host = app.kernel.root.get('transport.http')
            endpoint = urlsplit(host.endpoint)
            connection = http.client.HTTPConnection(endpoint.hostname,endpoint.port,timeout=5)
            try:
                connection.request('GET','/api/state')
                response = connection.getresponse()
                assert response.status == 200
                assert json.loads(response.read())['tick'] == 2
            finally:
                connection.close()
    if host is not None:
        assert not host.thread.is_alive()
        with socket.socket() as probe:
            if os.name != 'nt':
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(('127.0.0.1',endpoint.port))
