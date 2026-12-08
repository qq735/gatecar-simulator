"""Run a user-supplied Python controller with timeout/crash isolation, not a sandbox."""
import math,multiprocessing as mp


def _worker(conn,source):
    try:
        namespace={'__name__':'user_threewheel_controller'}
        exec(compile(source,'uploaded_controller.py','exec'),namespace)
        if not callable(namespace.get('step')):raise ValueError('需要step(sensors,state)函数。')
        state={};conn.send(('ready',None))
        while True:
            op,payload=conn.recv()
            if op=='close':break
            if op=='reset':
                state=namespace['reset'](payload)if callable(namespace.get('reset'))else{}
                conn.send(('ok',None))
            elif op=='step':conn.send(('ok',namespace['step'](payload,state)))
    except (EOFError,BrokenPipeError):pass
    except BaseException as exc:
        try:conn.send(('error',type(exc).__name__+': '+str(exc)[:1000]))
        except (OSError,BrokenPipeError):pass
    finally:conn.close()


class Controller:
    def __init__(self,source):
        ctx=mp.get_context('spawn');self.conn,child=ctx.Pipe()
        self.process=ctx.Process(target=_worker,args=(child,source),daemon=True)
        self.process.start();child.close()
        try:self._receive(8,'ready')
        except Exception:self.close();raise

    def _receive(self,timeout,expected='ok'):
        if not self.conn.poll(timeout):raise RuntimeError('控制代码响应超时，已停止。')
        try:status,value=self.conn.recv()
        except (EOFError,OSError)as exc:raise RuntimeError('控制代码进程退出。')from exc
        if status!=expected:raise RuntimeError(value)
        return value

    def reset(self,config):
        self.conn.send(('reset',config));self._receive(2)

    def step(self,sensors):
        self.conn.send(('step',sensors));result=self._receive(.15)
        if not isinstance(result,dict):raise ValueError('step必须返回字典。')
        allowed={'left_speed_m_s','right_speed_m_s','enabled','fan'}
        if 'steer_deg'in result:raise ValueError('三轮差速接口不接受steer_deg；请输出左右轮速度。')
        for k,v in result.items():
            if k not in allowed:continue
            if not isinstance(v,(int,float,bool))or not math.isfinite(v):raise ValueError('输出必须是有限数值：'+k)
        return dict(left_speed_m_s=float(result.get('left_speed_m_s',0)),
                    right_speed_m_s=float(result.get('right_speed_m_s',0)),
                    enabled=bool(result.get('enabled',False)),fan=float(result.get('fan',0)))

    def close(self):
        if getattr(self,'process',None)is None:return
        if self.process.is_alive():
            try:self.conn.send(('close',None))
            except(OSError,BrokenPipeError):pass
            self.process.join(.15)
            if self.process.is_alive():self.process.terminate();self.process.join(1)
        self.conn.close();self.process=None
