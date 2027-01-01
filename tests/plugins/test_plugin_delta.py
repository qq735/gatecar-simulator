"""Exercise the market's pinned-repository update path without the network."""
import hashlib
import io
import json
import zipfile
from urllib.parse import unquote
import re
import pytest

from gatecar_plugins import plugin_delta as delta
from gatecar_plugins import plugin_market as market

SHA='82'*20
REPO='https://github.com/demo/repo'
OFFER=dict(id='tiny-test',kind='code',github_url=REPO,commit=SHA,version='2.0.0')
ATTR=b'/.gitattributes export-ignore\n/tests export-ignore\n/dev/* export-ignore\n/dev/keep -export-ignore\n*.zip binary\n'
def blob(data):
    return hashlib.sha1(b'blob %d\0'%len(data)+data,usedforsecurity=False).hexdigest()

def archive(value):
    f=io.BytesIO()
    with zipfile.ZipFile(f,'w') as z:
        for name,data in [('large',b'Z'*2500000),('logic',value),('suffix',b'K'*50000)]:
            z.writestr(zipfile.ZipInfo(name,(2025,2,1,1,1,0)),data)
    return f.getvalue()

def manifest(version):
    return json.dumps(dict(schema='gatecar.plugin.v1',id=OFFER['id'],name='Test',version=version,entry='entry.py')).encode()

class Reply(io.BytesIO):
    status=200
    def __init__(self,data,cr=None):
        super().__init__(data)
        self.headers={'Content-Length':str(len(data))}
        if cr:
            self.status=206
            self.headers['Content-Range']=cr

@pytest.fixture
def remote(tmp_path,monkeypatch):
    old=tmp_path/'tiny-test'
    old.mkdir()
    local={'entry.py':b'def setup(host): pass\n','obsolete':b'old','media.zip':archive(b'old'),
           'gatecar-plugin.json':manifest('1.0.0'),'toolchain':b'A'*500000}
    for name,data in local.items():(old/name).write_bytes(data)
    files={**local,'gatecar-plugin.json':manifest('2.0.0'),'media.zip':archive(b'new code'),
           'a/文 件.txt':b'updated','tests/do-not-export':b'no','dev/no':b'no','dev/keep':b'yes','.gitattributes':ATTR,
           'nested/tests/keep':b'root rules do not apply here'}
    del files['obsolete']
    records=[]
    config={'truncated':False,'ignore':False,'bad':False,'wrong':False}
    def get(req,timeout):
        url=unquote(req.full_url)
        if 'api.github.com' in url:
            assert url=='https://api.github.com/repos/demo/repo/git/trees/'+SHA+'?recursive=1'
            tree=[dict(path=name,type='blob',mode='100644',size=len(data),sha=blob(data)) for name,data in files.items()]
            return Reply(json.dumps(dict(truncated=config['truncated'],tree=tree)).encode())
        prefix='https://raw.githubusercontent.com/demo/repo/'+SHA+'/'
        assert url.startswith(prefix)
        name=url[len(prefix):]
        value=files[name]
        interval=req.get_header('Range')
        records.append((name,interval))
        if config['bad'] and name=='gatecar-plugin.json':value=b'X'*len(value)
        if not interval or config['ignore']:return Reply(value)
        match=re.fullmatch(r'bytes=(\d+)-(\d+)',interval)
        start,end=map(int,match.groups())
        assert start<=end<len(value)
        return Reply(value[start:end+1],f'bytes {start}-{end}/{len(value)+int(config["wrong"])}')
    monkeypatch.setattr(delta.opener,'open',get)
    return old,files,records,config

def test_reuse_nested_ranges_and_private_snapshot(remote):
    old,files,records,config=remote
    item=market.inspect_offer(OFFER,old)
    try:
        assert not {'entry.py','toolchain','obsolete','tests/do-not-export','dev/no'}&{p for p,r in records}
        assert all(r for p,r in records if p=='media.zip')
        assert item.transfer['downloaded']<130000
        assert item.transfer['reused']>=2900000
        assert item.transfer['mode']=='incremental'
        assert (old/'gatecar-plugin.json').read_bytes()==manifest('1.0.0')
        (old/'entry.py').write_bytes(b'changed locally')
        expected={k:v for k,v in files.items() if k not in ('tests/do-not-export','dev/no','.gitattributes')}
        assert {p.relative_to(item.directory).as_posix():p.read_bytes() for p in item.directory.rglob('*') if p.is_file()}==expected
    finally:item.close()
    assert not item.directory.exists()

@pytest.mark.parametrize('case',['ignore','wrong','corrupt'])
def test_zip_fallback_refetches_one_file(remote,case):
    old,files,records,cfg=remote
    if case=='corrupt':
        with (old/'media.zip').open('r+b') as f:f.seek(100);f.write(b'!!')
    else:cfg[case]=True
    item=market.inspect_offer(OFFER,old)
    try:
        assert ('media.zip',None) in records
        assert not any(k=='toolchain' for k,v in records)
        assert (item.directory/'media.zip').read_bytes()==files['media.zip']
    finally:item.close()

@pytest.mark.parametrize('case',['truncated','attrs','empty','bad','escape','case','unsafe'])
def test_unsupported_or_digest_failure_uses_existing_pinned_review(remote,case,monkeypatch):
    old,files,records,cfg=remote
    if case=='attrs':files['.gitattributes']=b'*.py export-subst\n'
    if case=='empty':files.clear()
    if case=='escape':files['../bad']=b'!'
    if case=='case':files['ENTRY.py']=b'!'
    if case=='unsafe':files['toolchain:stream']=b'!'
    cfg[case]=True
    fallback=[]
    def full(url,sha):
        fallback.append((url,sha))
        raise ValueError('full review')
    monkeypatch.setattr(market,'download_plugin',full)
    with pytest.raises(ValueError,match='full review'):market.inspect_offer(OFFER,old)
    assert fallback==[(REPO,SHA)]
    assert not (old.parent/'bad').exists()
    assert (old/'obsolete').read_bytes()==b'old'
