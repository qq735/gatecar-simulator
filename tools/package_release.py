"""Build a source-only, reproducible release archive from an explicit allowlist."""
from pathlib import Path
import hashlib,json,zipfile,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
def package(output=None):
    import os
    from gatecar_version import VERSION
    if os.environ.get('GITHUB_REF_TYPE')=='tag' and os.environ.get('GITHUB_REF_NAME')!='v'+VERSION:
        raise ValueError('Release tag must match gatecar_version.VERSION')
    dest=Path(output) if output else ROOT/'dist/gatecar-simulator.zip';dest.parent.mkdir(parents=True,exist_ok=True)
    # Only version-controlled runtime assets are eligible; local imports are never scanned.
    import subprocess,re
    tracked=subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode('utf8').split('\0')
    root_names={'app_paths.py','gatecar_version.py','course.py','reference_course.py','room_course.py','simulation.py','native_core.py',
                'user_controller.py','server.py','start.py','start.sh','desktop.py','core_bridge.c','room_track.json',
                'requirements.txt','requirements-desktop.txt','requirements-dev.txt','README.md','NOTICE.md','LICENSE','使用教程.html'}
    modules={'collision.py','controller_worker.py','demo_avoidance.py','differential.py','hardware_link.py',
             'replay_store.py','server.py','sim_replay.py','start.py','track.py','workspace_controller.py','example_controller.py'}
    doc_names={'OPEN_FIELDS.md','UNIFIED_APP.md','CODE_IMPORT.md','中文使用教程.md','RELEASE_NOTES.md','PLUGIN_DEVELOPMENT.md','PLUGIN_KERNEL.md','SCENE_PLUGINS.md','SENSOR_PLUGINS.md','CONTROLLER_PLUGINS.md','APP_UPDATES.md','PLUGIN_ASSEMBLY_PLAN.md','APP_ASSEMBLY.md','ENGINES.md','UI_V2.md','FEATURE_PARITY.md'}
    tool_names={'tools/create_plugin.py','tools/verify_assembled_desktop.py'}
    asset_roots={'control_src','sdk','examples','web','gatecar_plugins','gatecar_kernel','gatecar_updates','integrations'}
    asset_extensions={'.py','.c','.cpp','.h','.js','.css','.html','.json','.glb','.svg','.png','.jpg','.md','.txt','.ps1'}
    files=set()
    for name in tracked:
        if not name:continue
        relative=Path(name);parts=relative.parts;p=ROOT/relative
        if not p.is_file() or p.is_symlink():continue
        allowed=name in root_names or name in tool_names
        if len(parts)>1 and parts[0] in asset_roots:
            allowed=p.suffix.lower() in asset_extensions or p.name.startswith('LICENSE')
        if parts[0]=='docs' and len(parts)==2:
            allowed=p.name in doc_names or p.suffix.lower() in {'.png','.jpg'}
        if parts[0]=='threewheel' and len(parts)>1:
            allowed=(len(parts)==2 and (p.name in modules or p.suffix in {'.js','.css','.html'} or p.name in {'README.md','requirements.txt','workspace-api.md','hardware-setup.md','LICENSE_gatecar_workspace.txt','中文使用教程.md'}))
            if parts[1] in {'sdk','examples','data','assets','vendor'}:
                allowed=p.suffix.lower() in asset_extensions or p.name.startswith('LICENSE')
        if {'build','dist','.venv','__pycache__','user_projects','replays'}.intersection(parts):allowed=False
        if allowed:
            raw=p.read_bytes()
            # Reject personal build paths; compiler discovery locations are portable defaults.
            if re.search(rb'(?:[A-Za-z]:[\\/]+Users[\\/]+|/Users/|/home/)[^\s"<>]+',raw):
                raise ValueError('Personal absolute path in release asset: '+name)
            if str(ROOT).encode('utf8') in raw or str(ROOT).replace('\\','/').encode('utf8') in raw:
                raise ValueError('Build workspace path in release asset: '+name)
            files.add(p)
    # Do not silently publish a source release missing a newly added package or
    # configuration merely because it was never added to version control.
    required={'integrations/open_field.py','integrations/gate_task.py','integrations/field_camera.py','docs/OPEN_FIELDS.md',
              'gatecar_plugins/assembly.py','gatecar_plugins/session.py','gatecar_plugins/_data_copy.py','gatecar_plugins/simulation_contracts.py',
              'gatecar_plugins/application_commands.py','gatecar_plugins/transport.py','gatecar_plugins/ui.py',
              'gatecar_plugins/builtin_services.py','gatecar_plugins/execution.py','gatecar_plugins/workbench.py','gatecar_plugins/workbench_plugins.py','gatecar_plugins/web/workbench-bridge.js','gatecar_plugins/web/workbench-heartbeat.js',
              'examples/desktop.json','examples/browser.json','examples/headless-minimal.json',
              'examples/headless-differential.json','examples/headless-steering.json'}
    for folder in ('gatecar_plugins/engines','examples/plugins/ui-default','examples/plugins/engine-minimal',
                   'examples/plugins/engine-differential','examples/plugins/engine-steering'):
        required.update(p.relative_to(ROOT).as_posix() for p in (ROOT/folder).rglob('*')
                        if p.is_file() and p.suffix.lower() in asset_extensions and '__pycache__' not in p.parts)
    included={p.relative_to(ROOT).as_posix() for p in files}
    missing=required-included
    if missing:raise ValueError('Required runtime assets are missing or untracked: '+', '.join(sorted(missing)))
    with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for p in sorted(files):
            info=zipfile.ZipInfo('gatecar-simulator/'+p.relative_to(ROOT).as_posix(),date_time=(2026,11,15,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=(0o755 if p.name=='start.sh' else 0o644)<<16
            z.writestr(info,p.read_bytes())
    with zipfile.ZipFile(dest) as z:assert z.testzip() is None
    result=dict(file=dest.name,bytes=dest.stat().st_size,files=len(files),sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    dest.with_suffix('.sha256').write_text(result['sha256']+'  '+dest.name+'\n',encoding='ascii')
    print(json.dumps(result),flush=True);return dest
if __name__=='__main__':package()
