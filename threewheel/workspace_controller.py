"""Compile editable C/C++ controllers and isolate crashes in a worker process.

The worker bounds response times; it is not a security sandbox. Only run source
you trust. The simulator owns each returned controller and must call close().
"""
from pathlib import Path, PurePosixPath
import ctypes
import hashlib
import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import tempfile
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent.parent))
from app_paths import BUILD_ROOT,RESOURCE_ROOT


ROOT = RESOURCE_ROOT / 'threewheel'
MAX_UPLOAD = 2_000_000
WORKSPACE_CAMERA = (188, 120)
FRAME_PIXELS = WORKSPACE_CAMERA[0] * WORKSPACE_CAMERA[1]
WORKSPACE_SDK = ('gatecar_api_v2.h', 'abi_v2.c', 'gatecar_draw.h', 'gatecar_draw.c')
COMPILE_TIMEOUT = 45
STEP_TIMEOUT = .1


class ControllerError(RuntimeError):
    pass


class CInputV2(ctypes.Structure):
    _fields_ = [('api_version', ctypes.c_int32), ('struct_size', ctypes.c_int32)]
    _fields_ += [(name, ctypes.c_double) for name in (
        'dt_s', 'time_s', 'wheelbase_m', 'track_width_m', 'counts_per_m',
        'motor_max_speed_m_s', 'speed_scale', 'adc_zero', 'mag_min_sum')]
    _fields_ += [(name, ctypes.c_int32) for name in ('adc_l', 'adc_r', 'wheel_l', 'wheel_r')]
    _fields_ += [(name, ctypes.c_double) for name in ('gyro_z_deg_s', 'visual_error_deg')]
    _fields_ += [(name, ctypes.c_int32) for name in (
        'frame_new', 'line_valid', 'gap_hint', 'arm', 'kill', 'differential')]
    _fields_ += [('frame_id', ctypes.c_uint32), ('frame_time_s', ctypes.c_double),
                ('camera_gray', ctypes.c_uint8 * FRAME_PIXELS)]


class CVision(ctypes.Structure):
    _fields_ = [(name, ctypes.c_int16 * WORKSPACE_CAMERA[1])
                for name in ('left_x', 'right_x', 'center_x')]
    _fields_ += [('aim_x', ctypes.c_int16), ('aim_y', ctypes.c_int16)]


class COutputV2(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double)
                for name in ('speed_m_s', 'steer_deg', 'fan', 'yaw_rate_deg_s')]
    _fields_ += [(name, ctypes.c_int32) for name in (
        'enabled', 'use_pwm', 'left_pwm', 'right_pwm', 'gate_state', 'fault')]
    _fields_ += [('vision', CVision)]


INPUT_FIELDS = tuple(name for name, _ in CInputV2._fields_
                     if name not in ('api_version', 'struct_size', 'camera_gray'))
OUTPUT_FIELDS = tuple(name for name, _ in COutputV2._fields_ if name != 'vision')


def find_compiler():
    """Use CC, PATH, then common local MinGW installations; never install tools."""
    explicit = os.environ.get('CC')
    if explicit:
        candidate = shutil.which(explicit) or (explicit if Path(explicit).is_file() else None)
        if candidate:
            return candidate
    for name in ('gcc', 'clang', 'cc'):
        candidate = shutil.which(name)
        if candidate:
            return candidate
    if os.name == 'nt':
        for drive in ('C', 'D', 'E'):
            for suffix in ('msys64/ucrt64/bin', 'msys64/mingw64/bin', 'msys2/ucrt64/bin'):
                candidate = Path(f'{drive}:/{suffix}/gcc.exe')
                if candidate.is_file():
                    return str(candidate)
    return None


def _cplusplus_compiler(compiler):
    path = Path(compiler)
    candidate = path.with_name(('clang++' if 'clang' in path.name else 'g++') + path.suffix)
    if candidate.is_file():
        return str(candidate)
    candidate = shutil.which('g++') or shutil.which('clang++')
    if candidate:
        return candidate
    raise ValueError('C++ 工作区需要 g++ 或 clang++ 编译器')


def _shared_command(compiler, sources, includes, output, cplusplus=False):
    compiler = _cplusplus_compiler(compiler) if cplusplus else compiler
    command = [compiler, '-O2', '-Wall', '-Wextra', '-std=c++17' if cplusplus else '-std=c11']
    command += ['-dynamiclib'] if sys.platform == 'darwin' else ['-shared']
    if os.name != 'nt':
        command.append('-fPIC')
    elif 'clang' not in Path(compiler).name:
        command += ['-static-libgcc'] + (['-static-libstdc++'] if cplusplus else [])
    for directory in includes:
        command += ['-I', directory]
    return command + sources + ['-o', output, '-lm']


def workspace_template():
    template = ROOT / 'examples' / 'workspace'
    return [dict(path=path.name, text=path.read_text(encoding='utf-8'))
            for path in sorted(template.iterdir()) if path.is_file()]


def workspace_files(files):
    """Validate portable names before writing, including Windows device names."""
    if not isinstance(files, list) or not 1 <= len(files) <= 100:
        raise ValueError('工作区需要 1 到 100 个 C/C++ 源文件和头文件')
    result, occupied, total = {}, set(), 0
    reserved = {'gatecar_api.h', 'abi.c', *WORKSPACE_SDK}
    for item in files:
        if (not isinstance(item, dict) or not isinstance(item.get('path'), str)
                or not isinstance(item.get('text'), str)):
            raise ValueError('工作区文件需要文件名和文本')
        name = item['path']
        parts = name.split('/')
        if (len(name) > 140 or PurePosixPath(name).suffix not in {'.c', '.cpp', '.h', '.hpp'}
                or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part)
                       or part.endswith('.')
                       or re.fullmatch(r'(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:[.].*)?', part, re.I)
                       for part in parts)
                or parts[-1].lower() in reserved):
            raise ValueError('工作区文件名无效：' + name)
        key = name.lower()
        if key in occupied or any(key.startswith(p + '/') or p.startswith(key + '/') for p in occupied):
            raise ValueError('工作区文件名重复或冲突：' + name)
        occupied.add(key)
        data = item['text'].encode('utf-8')
        total += len(data)
        if total > MAX_UPLOAD:
            raise ValueError('工作区源码超过 2 MB')
        result[name] = data
    return result


def _vision_preview(vision, rgb_address):
    width, height = WORKSPACE_CAMERA
    preview = {name: [x if 0 <= x < width else -1 for x in getattr(vision, name)]
               for name in ('left_x', 'right_x', 'center_x')}
    if rgb_address:
        preview['image_rgb'] = ctypes.string_at(rgb_address, 3 * FRAME_PIXELS)
    if 0 <= vision.aim_x < width and 0 <= vision.aim_y < height:
        preview['aim'] = [vision.aim_x, vision.aim_y]
    if len(preview) > 3 or any(x >= 0 for row in preview.values() for x in row):
        return preview
    return None


def _worker(conn, path, compiler_directory):
    """Load the compiled library only in this disposable child process."""
    dll_directory = None
    try:
        if os.name == 'nt' and hasattr(os, 'add_dll_directory'):
            dll_directory = os.add_dll_directory(compiler_directory)
        library = ctypes.CDLL(path)
        for name in ('gatecar_api_version', 'gatecar_input_size', 'gatecar_output_size'):
            function = getattr(library, name)
            function.argtypes, function.restype = [], ctypes.c_int
        if (library.gatecar_api_version() != 2
                or library.gatecar_input_size() != ctypes.sizeof(CInputV2)
                or library.gatecar_output_size() != ctypes.sizeof(COutputV2)):
            raise ValueError('C 接口版本或结构体大小不匹配，请使用仿真器提供的 SDK')
        library.gatecar_reset.argtypes, library.gatecar_reset.restype = [], None
        library.gatecar_step.argtypes = [ctypes.POINTER(CInputV2), ctypes.POINTER(COutputV2)]
        library.gatecar_step.restype = None
        library.gatecar_draw_reset_frame.argtypes, library.gatecar_draw_reset_frame.restype = [], None
        library.gatecar_draw_frame.argtypes, library.gatecar_draw_frame.restype = [], ctypes.c_void_p
        inputs = CInputV2()
        inputs.api_version, inputs.struct_size = 2, ctypes.sizeof(CInputV2)
        conn.send(('ready', None))
        while True:
            operation, payload = conn.recv()
            if operation == 'close':
                break
            if operation == 'reset':
                library.gatecar_reset()
                ctypes.memset(ctypes.addressof(inputs) + CInputV2.camera_gray.offset, 0, FRAME_PIXELS)
                conn.send(('ok', None))
            elif operation == 'step':
                for name in INPUT_FIELDS:
                    setattr(inputs, name, payload.get(name, 0))
                if inputs.frame_new:
                    ctypes.memmove(ctypes.addressof(inputs) + CInputV2.camera_gray.offset,
                                   payload['camera_gray'], FRAME_PIXELS)
                outputs = COutputV2()
                ctypes.memset(ctypes.addressof(outputs.vision), 255, ctypes.sizeof(CVision))
                library.gatecar_draw_reset_frame()
                library.gatecar_step(ctypes.byref(inputs), ctypes.byref(outputs))
                result = {name: getattr(outputs, name) for name in OUTPUT_FIELDS}
                if inputs.frame_new:
                    result['vision'] = _vision_preview(outputs.vision, library.gatecar_draw_frame())
                conn.send(('ok', result))
    except (EOFError, BrokenPipeError):
        pass
    except BaseException as exc:
        try:
            conn.send(('error', type(exc).__name__ + ': ' + str(exc)[:3000]))
        except (EOFError, OSError):
            pass
    finally:
        if dll_directory is not None:
            dll_directory.close()
        conn.close()


class WorkspaceController:
    api_version = 2

    def __init__(self, path, manifest, compiler_directory, workspace, step_timeout=STEP_TIMEOUT):
        self.path = str(path)
        self.manifest = manifest
        self.workspace = workspace
        self.step_timeout = step_timeout
        self.process = None
        self.conn = None
        context = mp.get_context('spawn')
        self.conn, child = context.Pipe()
        self.process = context.Process(target=_worker, args=(child, self.path, compiler_directory), daemon=True)
        try:
            self.process.start()
            child.close()
            self._receive(8, 'ready')
        except Exception:
            child.close()
            self.close()
            raise

    def _receive(self, timeout, expected='ok'):
        try:
            if not self.conn.poll(timeout):
                raise ControllerError('用户代码响应超时，已停止测试')
            status, value = self.conn.recv()
        except (EOFError, OSError) as exc:
            raise ControllerError('用户代码进程已退出，可能崩溃或访问了无效内存') from exc
        if status != expected:
            raise ControllerError(str(value))
        return value

    def _call(self, operation, payload, timeout):
        if self.process is None:
            raise ControllerError('用户代码进程已关闭')
        try:
            self.conn.send((operation, payload))
            return self._receive(timeout)
        except Exception:
            self.close()
            raise

    def reset(self, config):
        return self._call('reset', config, 2)

    def step(self, sensors):
        if not isinstance(sensors, dict):
            raise ControllerError('传感器输入必须是字典')
        if sensors.get('frame_new'):
            gray = sensors.get('camera_gray')
            if not isinstance(gray, bytes) or len(gray) != FRAME_PIXELS:
                raise ControllerError('新相机帧需要 188×120 字节的 camera_gray')
        raw = self._call('step', sensors, self.step_timeout)
        if not isinstance(raw, dict):
            raise ControllerError('控制代码返回值必须是字典')
        for name in OUTPUT_FIELDS:
            value = raw.get(name)
            if not isinstance(value, (int, float, bool)) or not math.isfinite(value):
                self.close()
                raise ControllerError('输出必须为有限数值：' + name)
        for name, maximum in (('gate_state', 4), ('fault', 6)):
            if not 0 <= raw[name] <= maximum:
                self.close()
                raise ControllerError(name + f' 需要是 0..{maximum} 整数')
        raw['vision'] = raw.get('vision')
        return raw

    def close(self):
        process = self.process
        if process is not None:
            if process.pid is not None and process.is_alive():
                try:
                    self.conn.send(('close', None))
                except (EOFError, OSError):
                    pass
                process.join(.15)
                if process.is_alive():
                    process.terminate()
                    process.join(1)
                if process.is_alive():
                    process.kill()
                    process.join(1)
            self.conn.close()
            self.process = None
        if self.workspace is not None:
            workspace, self.workspace = self.workspace, None
            workspace.cleanup()


def compile_workspace(files):
    """Return (candidate, diagnostics), leaving activation to the simulator.

    A failed build cannot replace an existing controller. Each .c translation
    unit is compiled as C even when a workspace also contains .cpp files.
    """
    files = workspace_files(files)
    c_sources = [name for name in files if name.endswith('.c')]
    cpp_sources = [name for name in files if name.endswith('.cpp')]
    if not 1 <= len(c_sources) + len(cpp_sources) <= 30:
        raise ValueError('工作区需要 1 到 30 个 .c 或 .cpp 源文件')
    compiler = find_compiler()
    if not compiler:
        raise ValueError('编译工作区需要 GCC 或 Clang，请安装并加入 PATH')
    build = BUILD_ROOT / 'threewheel' / 'user_projects'
    build.mkdir(parents=True, exist_ok=True)
    workspace = tempfile.TemporaryDirectory(prefix='editor_', dir=build)
    root = Path(workspace.name)
    try:
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for name in WORKSPACE_SDK:
            (root / name).write_bytes((ROOT / 'sdk' / name).read_bytes())
        diagnostics = []

        def compile_command(command):
            try:
                result = subprocess.run(command, cwd=root, capture_output=True, text=True,
                                        encoding='utf-8', errors='replace', timeout=COMPILE_TIMEOUT)
            except subprocess.TimeoutExpired as exc:
                raise ValueError('C/C++ 编译超时') from exc
            # Source arguments are relative; remove the compiler's cwd prefix
            # too so the editor can link filename:line:column diagnostics.
            message = result.stderr.replace(str(root) + os.sep, '').replace(root.as_posix() + '/', '')
            if message:
                diagnostics.append(message)
            if result.returncode:
                raise ValueError('C/C++ 编译失败\n' + ''.join(diagnostics)[-12000:])

        includes = sorted({'.', *(str(PurePosixPath(name).parent) for name in c_sources + cpp_sources)})
        output = 'gatecar.dll' if os.name == 'nt' else 'gatecar.dylib' if sys.platform == 'darwin' else 'gatecar.so'
        c_sources = [name for name in WORKSPACE_SDK if name.endswith('.c')] + c_sources
        if cpp_sources:
            objects = []
            for index, name in enumerate(c_sources):
                obj = f'gatecar_{index}.o'
                command = [compiler, '-O2', '-Wall', '-Wextra', '-std=c11', '-c']
                if os.name != 'nt':
                    command.append('-fPIC')
                for directory in includes:
                    command += ['-I', directory]
                compile_command(command + [name, '-o', obj])
                objects.append(obj)
            sources = cpp_sources + objects
        else:
            sources = c_sources
        compile_command(_shared_command(compiler, sources, includes, output, bool(cpp_sources)))
        digest = hashlib.sha256()
        for name, data in sorted(files.items()):
            digest.update(name.encode('utf-8') + b'\0' + data + b'\0')
        diagnostics = ''.join(diagnostics)[-12000:]
        manifest = dict(filename='workspace', name='C/C++ 工作区', language='c++' if cpp_sources else 'c',
                        api_version=2, sha256=digest.hexdigest(), file_count=len(files),
                        compiler=Path(compiler).name, compiler_output=diagnostics)
        controller = WorkspaceController(root / output, manifest, str(Path(compiler).resolve().parent), workspace)
        return controller, diagnostics
    except Exception:
        workspace.cleanup()
        raise
