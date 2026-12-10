"""A busy UI may pause consumption of the 15 MB CAD response."""
import hashlib
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit
import pytest
from gatecar_plugins.assembly import Application
from test_workbench_viewport import browser_configuration,ROOT

@pytest.mark.parametrize('surface',['native','v2'])
def test_cad_response_survives_a_temporarily_stalled_reader(tmp_path,surface):
    with Application(browser_configuration(tmp_path),ROOT/'examples') as app:
        if surface=='native':
            endpoint=app.kernel.root.get('application.workbench').endpoint;path='/assets/vehicle_threewheel.glb'
        else:
            endpoint=app.kernel.root.get('transport.http').endpoint
            row=next(r for r in app.kernel.root.get('ui.host').catalog()['contributions'] if r['service']=='ui.panel.view3d')
            path=f"/api/ui/assets/{row['service']}/{row['generation']}/assets/vehicle_threewheel.glb"
        url=urlsplit(endpoint)
        with socket.socket() as connection:
            connection.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,65536)
            connection.settimeout(20);connection.connect((url.hostname,url.port))
            connection.sendall(f'GET {path} HTTP/1.0\r\nHost: {url.netloc}\r\n\r\n'.encode())
            headers=b''
            while not headers.endswith(b'\r\n\r\n'):
                byte=connection.recv(1);assert byte;headers+=byte
            assert headers.startswith(b'HTTP/1.0 200')
            time.sleep(4)  # Longer than the idle-header timeout, then resume.
            result=[]
            while chunk:=connection.recv(262144):result.append(chunk)
        actual=b''.join(result)
        expected=(ROOT/'threewheel/assets/vehicle_threewheel.glb').read_bytes()
        assert len(actual)==len(expected),'CAD response truncated after a temporary reader stall'
        assert hashlib.sha256(actual).digest()==hashlib.sha256(expected).digest()
