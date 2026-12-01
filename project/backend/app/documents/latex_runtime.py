"""Application-local MiKTeX recovery and bounded compiler process ownership.

Installed TeX resources are read-only. A portable profile is created only after
the ordinary compiler reports an uninitialised/inaccessible user setup.
"""
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import time

from .templates import DocumentError


def runtime_directory(folder, explicit=None):
    if explicit is not None:
        return Path(explicit).resolve()
    folder = Path(folder).resolve()
    for ancestor in folder.parents:
        if ancestor.name in ('documents', 'report-tmp', 'reports'):
            return ancestor.parent / 'runtime' / 'latex'
    return folder.parent / '.latex-runtime'


def profile_directory(command, root):
    digest = hashlib.sha256(str(Path(command).resolve()).encode('utf-8')).hexdigest()[:12]
    return Path(root) / ('miktex-' + digest)


@contextmanager
def compiler_lock(root, cancelled, deadline):
    """Serialize a shared profile across API exports and the durable worker."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'compile.lock').open('a+b') as stream:
        stream.seek(0, 2)
        if not stream.tell():
            stream.write(b'0')
            stream.flush()
        locked = False
        try:
            while not locked:
                if cancelled():
                    raise InterruptedError('用户取消文档编译。')
                if time.monotonic() >= deadline:
                    raise DocumentError('等待排版工具超时，请稍后重试。', 503)
                try:
                    stream.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                except (BlockingIOError, OSError):
                    time.sleep(.1)
            yield
        finally:
            if locked:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_UN)


def portable_environment(command, profile, base):
    command = Path(command).resolve()
    install = command.parents[3]
    if not (install / 'miktex' / 'config').is_dir():
        raise DocumentError('无法定位本机 MiKTeX 资源，请检查安装路径。', 503)
    profile = Path(profile).resolve()
    for directory in ('config', 'data', 'common-config', 'common-data'):
        (profile / directory / 'miktex' / 'config').mkdir(parents=True, exist_ok=True)
    startup = profile / 'miktexstartup.ini'
    content = '[Auto]\nConfig=Portable\n[Setup]\nVersion=2.9\n[Paths]\n'
    for name, directory in (('UserConfig', 'config'), ('UserData', 'data'),
                            ('CommonConfig', 'common-config'), ('CommonData', 'common-data')):
        content += name + '=' + (profile / directory).as_posix() + '\n'
    content += f'UserInstall={install.as_posix()}\nCommonInstall={install.as_posix()}\n'
    if not startup.exists() or startup.read_text(encoding='utf-8') != content:
        startup.write_text(content, encoding='utf-8')
    ini = profile / 'config' / 'miktex' / 'config' / 'miktex.ini'
    if not ini.exists():
        ini.write_text('[Core]\nLastUserMaintenance=1\n[MPM]\nAutoInstall=0\n', encoding='utf-8')
    env = {**base, 'MIKTEX_USERSTARTUPFILE': str(startup), 'MIKTEX_COMMONSTARTUPFILE': str(startup),
           'MIKTEX_USERINSTALL': str(install), 'MIKTEX_COMMONINSTALL': str(install), 'MIKTEX_ENABLE_INSTALLER': '0'}
    for name, directory in (('USERCONFIG', 'config'), ('USERDATA', 'data'),
                            ('COMMONCONFIG', 'common-config'), ('COMMONDATA', 'common-data')):
        env['MIKTEX_' + name] = str(profile / directory)
    return env


def needs_portable(log):
    text = str(log).casefold()
    return any(marker in text for marker in ('fresh tex installation', 'finish the setup',
               'regcreatekeyexw', 'miktex configuration utility', 'windows api error 5:'))


def prepare_portable(command, profile, environment, cancelled, deadline):
    """Prepare maps and format before TeX opens the shared filename database.

    MiKTeX normally starts maintenance from every child application. Running it
    while XeTeX owns an FNDB mapping prevents replacement on Windows. Explicit
    setup followed by disabled maintenance in *all* tools avoids that race.
    """
    profile = Path(profile)
    marker = profile / 'ready'
    fmt = profile / 'data' / 'miktex' / 'data' / 'le' / 'xetex' / 'xelatex.fmt'
    if marker.is_file() and fmt.is_file():
        return
    binary = Path(command).parent
    utility = binary / ('miktex.exe' if os.name == 'nt' else 'miktex')
    engine = binary / ('miktex-xetex.exe' if os.name == 'nt' else 'miktex-xetex')
    common = ['--miktex-disable-installer', '--miktex-disable-maintenance', '--miktex-disable-diagnose']
    # One MiKTeX Utility is itself the explicit maintenance command, not an
    # App wrapper; unlike engine/converter binaries it has no maintenance flag.
    utility_flags = ['--disable-installer']
    def run(args, cwd, name):
        code = run_tool(args, cwd, environment, profile / name, cancelled, deadline)
        if code:
            raise DocumentError('本机 MiKTeX 独立排版环境初始化失败，请检查排版日志。', 503)
    # MiKTeX 24's legacy update-fndb=DIR silently refreshes all registered roots
    # and tries to write into the installation. No FNDB refresh is required:
    # the format is supplied by explicit path and installed packages are read.
    run([str(utility), *utility_flags, 'fontmaps', 'configure'], profile, 'setup-maps.log')
    fmt.parent.mkdir(parents=True, exist_ok=True)
    run([str(engine), *common, '--no-shell-escape', '--interaction=nonstopmode', '--initialize',
         '--halt-on-error', '--alias=xelatex', '--job-name=xelatex', '--enable-etex', 'xelatex.ini'],
        fmt.parent, 'setup-format.log')
    if not fmt.is_file():
        raise DocumentError('MiKTeX 未生成所需的 XeLaTeX 格式文件。', 503)
    marker.write_text('Prepared application-local format and font maps.\n', encoding='utf-8')


class _WindowsJob:
    """KILL_ON_JOB_CLOSE also terminates format/font/PDF helper descendants."""
    def __init__(self):
        self.handle = None
        if os.name != 'nt':
            return
        from ctypes import wintypes
        class Limits(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64),
                        ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]
        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]
        class Extended(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', Limits), ('IoInfo', IO), ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.CreateJobObjectW(None, None)
        if handle:
            limits = Extended()
            limits.BasicLimitInformation.LimitFlags = 0x2000
            if kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                self.handle, self.kernel = handle, kernel
            else:
                kernel.CloseHandle(handle)

    def assign(self, process):
        if os.name == 'nt' and not self.handle:
            raise DocumentError('无法建立本机编译进程隔离，请检查 Windows 进程权限。', 503)
        if self.handle and not self.kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            self.close()
            raise DocumentError('无法隔离本机编译子进程，请检查 Windows 进程权限。', 503)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def run_tool(args, folder, environment, log_path, cancelled, deadline):
    job = _WindowsJob()
    process = None
    try:
        with Path(log_path).open('wb') as log:
            process = subprocess.Popen(args, cwd=folder, env=environment, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                                       start_new_session=os.name != 'nt')
            job.assign(process)
            while process.poll() is None:
                if cancelled():
                    raise InterruptedError('用户取消文档编译。')
                if time.monotonic() >= deadline:
                    raise DocumentError('XeLaTeX 编译超时，保留待编译状态。', 503)
                time.sleep(.1)
            return process.returncode
    finally:
        if process is not None and process.poll() is None:
            if os.name == 'nt' and not job.handle:
                # Only this just-spawned compiler tree is addressed; no shell.
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True,
                               timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            elif os.name != 'nt':
                os.killpg(process.pid, signal.SIGKILL)
        job.close()
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)
