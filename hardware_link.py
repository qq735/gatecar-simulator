"""Read GC1 telemetry from a local serial port, without writing to the vehicle."""
from collections import deque
import csv
import io
import math
import threading
import time

FIELDS = ('seq','t_ms','left_m_s','right_m_s','yaw_deg_s','battery_v','left_pwm','right_pwm')
BAUD_RATES = (9600,19200,38400,57600,115200,230400,460800,921600)
U32 = 0xffffffff


def parse_frame(line):
    items = line.decode('ascii').strip().split(',')
    if len(items) != 9 or items[0] != 'GC1':
        raise ValueError('无效 GC1 帧')
    values = [int(v) if index in (0,1,6,7) else float(v) for index,v in enumerate(items[1:])]
    if not (all(math.isfinite(v) for v in values) and all(0<=v<=U32 for v in values[:2])
            and all(abs(v)<=10000 for v in values[6:]) and 0<=values[5]<=100):
        raise ValueError('GC1 数值超出范围')
    return dict(zip(FIELDS,values))


def serial_ports():
    try:
        from serial.tools import list_ports
    except ImportError:
        return dict(available=False,ports=[],error='请安装 pyserial：python -m pip install pyserial==3.5')
    return dict(available=True,ports=[dict(port=p.device,name=p.description) for p in sorted(list_ports.comports())])


class Telemetry:
    def __init__(self):
        self.lock=threading.Lock()
        self.lifecycle=threading.Lock()
        self.thread=None
        self.stop=None
        self.source=None
        self.port=None
        self.error=''
        self.history=deque(maxlen=30000)
        self.last=None
        self.bad=0
        self.lost=0
        self.received=0
        self.elapsed=0
        self.last_receive=None

    def connect(self,port=None,baud=115200,*,demo=False):
        if type(baud) is not int or baud not in BAUD_RATES:
            raise ValueError('请选择支持的串口波特率。')
        with self.lifecycle:
            self._disconnect()
            serial_port=None
            if not demo:
                options=serial_ports()
                if not options['available']:
                    raise ValueError(options['error'])
                if port not in {item['port'] for item in options['ports']}:
                    raise ValueError('请选择当前已连接的串口。')
                import serial
                serial_port=serial.Serial(port=None,baudrate=baud,timeout=.15,rtscts=False,dsrdtr=False)
                serial_port.dtr=False
                serial_port.rts=False
                serial_port.port=port
                try:
                    serial_port.open()
                except (OSError,ValueError) as exc:
                    serial_port.close()
                    raise ValueError(f'打开 {port} 失败：{exc}') from exc
            with self.lock:
                self.history.clear()
                self.last=None
                self.bad=self.lost=self.received=self.elapsed=0
                self.last_receive=None
                self.error=''
                self.source='demo' if demo else 'serial'
                self.port=port
                self.stop=threading.Event()
                runner=self._demo if demo else self._read_serial
                self.thread=threading.Thread(target=runner,args=() if demo else (serial_port,),daemon=True)
                self.thread.start()
        return self.snapshot()

    def _disconnect(self):
        if self.stop is not None:
            self.stop.set()
        if self.thread is not None:
            self.thread.join(1)
            if self.thread.is_alive():
                raise RuntimeError('串口仍在关闭，请稍后重试。')
        self.thread=None
        self.stop=None
        with self.lock:
            self.source=None
            self.port=None

    def close(self):
        with self.lifecycle:
            self._disconnect()

    def accept(self,line):
        try:
            frame=parse_frame(line)
        except (ValueError,UnicodeError,OverflowError):
            with self.lock:
                self.bad+=1
            return
        with self.lock:
            if self.last is not None:
                delta=(frame['seq']-self.last['seq'])&U32
                elapsed=(frame['t_ms']-self.last['t_ms'])&U32
                if not delta or not elapsed or delta>U32//2 or elapsed>U32//2:
                    self.bad+=1
                    return
                self.lost+=delta-1
                self.elapsed+=elapsed
            self.last=frame
            self.last_receive=time.monotonic()
            self.received+=1
            self.history.append(dict(elapsed_ms=self.elapsed,**frame))

    def _read_serial(self,port):
        line=bytearray()
        oversized=False
        try:
            while not self.stop.is_set():
                for byte in port.read(min(4096,max(1,port.in_waiting))):
                    if byte==10:
                        self.accept(b'' if oversized else bytes(line))
                        line.clear()
                        oversized=False
                    elif not oversized:
                        line.append(byte)
                        if len(line)>256:
                            line.clear()
                            oversized=True
        except (OSError,ValueError) as exc:
            with self.lock:
                self.error=f'串口断开或读取失败：{exc}'
        finally:
            port.close()

    def _demo(self):
        index=0
        while not self.stop.is_set():
            t=index*.05
            left=.55+.15*math.sin(t*2)
            right=.60+.12*math.sin(t*2+.8)
            self.accept(f'GC1,{index},{index*50},{left:.3f},{right:.3f},{math.degrees((right-left)/.155):.2f},11.80,2800,3100'.encode('ascii'))
            if self.stop.wait(.05):
                break
            index+=1

    def snapshot(self):
        with self.lock:
            age=None if self.last_receive is None else time.monotonic()-self.last_receive
            state='error' if self.source and self.error else 'disconnected' if not self.source else 'live' if age is not None and age<1.5 else 'waiting'
            return dict(status=state,source=self.source,port=self.port,error=self.error if self.source else '',received=self.received,
                        lost=self.lost,bad=self.bad,latest=self.history[-1] if self.history else None,
                        samples=list(self.history)[-240:],retained=len(self.history))

    def csv(self):
        with self.lock:
            rows=list(self.history)
        result=io.StringIO()
        writer=csv.DictWriter(result,fieldnames=('elapsed_ms',*FIELDS))
        writer.writeheader()
        writer.writerows(rows)
        return result.getvalue()
