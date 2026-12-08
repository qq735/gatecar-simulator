"""Explicit user-triggered serial and TCP transport, with bounded reads."""
import ctypes
import re
import socket
import struct
import sys
from ctypes import wintypes


class Transport:
    def __init__(self):
        self.connection = None
        self.kernel = None
        self.handle = None

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def serial(self, port, baud):
        if sys.platform != 'win32' or not re.fullmatch(r'COM[1-9][0-9]{0,3}', port):
            raise ValueError('请选择 Windows COM 串口')
        if baud not in (9600, 19200, 38400, 57600, 115200, 230400):
            raise ValueError('波特率无效')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetCommState.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        kernel.SetCommState.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        kernel.SetCommTimeouts.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        kernel.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        kernel.WriteFile.argtypes = kernel.ReadFile.argtypes
        handle = kernel.CreateFileW(chr(92)*2 + '.' + chr(92) + port, 0xC0000000, 0, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self.kernel, self.handle = kernel, handle
        try:
            state = ctypes.create_string_buffer(28)
            struct.pack_into('<I', state, 0, 28)
            if not kernel.GetCommState(handle, state):
                raise ctypes.WinError(ctypes.get_last_error())
            struct.pack_into('<I', state, 4, baud)
            struct.pack_into('<I', state, 8, 1)
            struct.pack_into('BBB', state, 18, 8, 0, 0)
            timeouts = (wintypes.DWORD * 5)(0xFFFFFFFF, 0, 200, 0, 500)
            if not kernel.SetCommState(handle, state) or not kernel.SetCommTimeouts(handle, timeouts):
                raise ctypes.WinError(ctypes.get_last_error())
        except Exception:
            self.close()
            raise

    def action(self, args):
        action = args.get('action')
        if action == 'close':
            self.close()
            return {'connected': False}
        if action == 'connect':
            self.close()
            if args.get('mode') == 'serial':
                self.serial(str(args.get('host', '')), int(args.get('port', 115200)))
            elif args.get('mode') == 'tcp':
                self.connection = socket.create_connection((str(args['host']), int(args['port'])), timeout=1)
                self.connection.settimeout(.2)
            else:
                raise ValueError('连接类型无效')
            return {'connected': True}
        if self.connection is None and self.handle is None:
            raise ValueError('请先连接设备')
        if action == 'write':
            raw = bytes.fromhex(str(args.get('hex', '')))
            if len(raw) > 4096:
                raise ValueError('每次最多发送 4096 字节')
            if self.connection:
                self.connection.sendall(raw)
                return {'written': len(raw)}
            buffer = ctypes.create_string_buffer(raw)
            written = wintypes.DWORD()
            if not self.kernel.WriteFile(self.handle, buffer, len(raw), ctypes.byref(written), None):
                raise ctypes.WinError(ctypes.get_last_error())
            return {'written': written.value}
        if action == 'read':
            if self.connection:
                try:
                    raw = self.connection.recv(4096)
                except socket.timeout:
                    raw = b''
            else:
                buffer = ctypes.create_string_buffer(4096)
                count = wintypes.DWORD()
                if not self.kernel.ReadFile(self.handle, buffer, 4096, ctypes.byref(count), None):
                    raise ctypes.WinError(ctypes.get_last_error())
                raw = buffer.raw[:count.value]
            return {'hex': raw.hex()}
        raise ValueError('通信操作无效')
