from pathlib import Path
import importlib.util,subprocess,sys,venv
ROOT=Path(__file__).resolve().parent

def main():
    for s in(sys.stdout,sys.stderr):
        if hasattr(s,'reconfigure'):s.reconfigure(encoding='utf-8')
    if sys.version_info<(3,10):raise SystemExit('请安装64位Python3.10或更新版本。')
    missing=[p for p in('numpy','scipy','shapely','serial')if importlib.util.find_spec(p)is None]
    if missing:
        env=ROOT/'.venv';exe=env/('Scripts/python.exe'if sys.platform=='win32'else'bin/python')
        if not exe.exists():venv.EnvBuilder(with_pip=True).create(env)
        subprocess.check_call([str(exe),'-m','pip','install','-r',str(ROOT/'requirements.txt')])
        return subprocess.call([str(exe),str(ROOT/'server.py'),*sys.argv[1:]])
    from server import main as serve
    serve();return 0

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:print('启动失败：',exc);input('按回车关闭。');sys.exit(1)
