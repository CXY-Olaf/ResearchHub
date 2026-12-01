"""User-scoped encrypted model settings, atomically shared by API and worker.

Windows DPAPI protects credentials for the current Windows user. Other systems
must provide an explicit protector; there is deliberately no plaintext fallback.
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from . import settings

MODES = {'auto', 'disabled', 'codex_cli', 'openai_compatible'}


class ModelConfigError(ValueError):
    """A user-visible fixed diagnostic that never embeds credential material."""


class _Blob(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(value: bytes, decrypt=False) -> bytes:
    if os.name != 'nt':
        raise ModelConfigError('此平台尚未配置安全密钥存储；不允许以明文保存 API Key。')
    data = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    source = _Blob(len(value), data)
    output = _Blob()
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN; no LOCAL_MACHINE flag: current user scope.
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ModelConfigError('无法解密已保存密钥；请在原 Windows 用户下运行或重新输入。' if decrypt else 'Windows 无法加密密钥，配置未保存。')
    try:
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        kernel32.LocalFree(output.pbData)


def protect(value: str) -> str:
    return base64.b64encode(_dpapi(value.encode('utf-8'))).decode('ascii')


def unprotect(value: str) -> str:
    try:
        return _dpapi(base64.b64decode(value, validate=True), decrypt=True).decode('utf-8')
    except ModelConfigError:
        raise
    except Exception:
        raise ModelConfigError('已保存密钥无法解密；请重新输入。') from None


def validate_base_url(value: str) -> str:
    value = value.strip().rstrip('/')
    if not value:
        return ''
    try:
        parsed = urlsplit(value)
        port = parsed.port
        local = parsed.hostname in ('localhost', '127.0.0.1', '::1')
        valid = parsed.scheme == 'https' or parsed.scheme == 'http' and local
        if not valid or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError()
        if port is not None and not 1 <= port <= 65535:
            raise ValueError()
    except ValueError:
        raise ModelConfigError('Base URL 必须为 HTTPS，或本机 localhost HTTP；不可包含账号、密码、查询参数或片段。') from None
    return value


@dataclass(frozen=True, repr=False)
class Snapshot:
    mode: str
    base_url: str
    model: str
    api_key: str = ''
    codex_model: str = ''
    saved: bool = False
    error: str = ''
    key_saved: bool = False

    def __repr__(self):
        return f'Snapshot(mode={self.mode!r}, has_key={bool(self.api_key)}, saved={self.saved})'

    def getenv(self, name, default=None):
        values = {'ANALYZER_MODE': self.mode, 'LLM_BASE_URL': self.base_url,
                  'LLM_MODEL': self.model, 'LLM_API_KEY': self.api_key,
                  'OPENAI_API_KEY': '', 'CODEX_MODEL': self.codex_model}
        return values.get(name, os.getenv(name, default))

    def public(self):
        return {'mode': self.mode, 'base_url': self.base_url, 'model': self.model,
                'has_key': bool(self.api_key) or self.key_saved, 'key_accessible': bool(self.api_key),
                'config_error': self.error, 'saved': self.saved}


def _path(data_dir=None):
    return Path(data_dir if data_dir is not None else settings.DATA) / 'model-config.json'


def _read(data_dir=None):
    path = _path(data_dir)
    if not path.exists():
        return None
    try:
        if path.stat().st_size > 100000:
            raise ValueError()
        value = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value, dict) or value.get('schema_version') != 1 or value.get('mode') not in MODES:
            raise ValueError()
        return value
    except Exception:
        raise ModelConfigError('模型配置文件损坏或版本不受支持，请重新保存配置。') from None


def snapshot(data_dir=None) -> Snapshot:
    try:
        value = _read(data_dir)
        if value is None:
            base = validate_base_url(os.getenv('LLM_BASE_URL', ''))
            return Snapshot(mode=os.getenv('ANALYZER_MODE', 'auto').lower(), base_url=base,
                            model=os.getenv('LLM_MODEL', ''), api_key=os.getenv('LLM_API_KEY') or os.getenv('OPENAI_API_KEY') or '',
                            codex_model=os.getenv('CODEX_MODEL', ''))
        model = str(value.get('model') or '')
        base = validate_base_url(str(value.get('base_url') or ''))
        codex_model = model if value['mode'] == 'codex_cli' else os.getenv('CODEX_MODEL', '')
        try:
            key = unprotect(value['key_ciphertext']) if value.get('key_ciphertext') else ''
        except ModelConfigError as exc:
            return Snapshot(mode=value['mode'], base_url=base, model=model, codex_model=codex_model,
                            saved=True, error=str(exc), key_saved=bool(value.get('key_ciphertext')))
        return Snapshot(mode=value['mode'], base_url=base, model=model, api_key=key,
                        codex_model=codex_model, saved=True, key_saved=bool(value.get('key_ciphertext')))
    except ModelConfigError as exc:
        # Never fall back to an environment key after explicit clear/config corruption.
        return Snapshot(mode='disabled', base_url='', model='', saved=True, error=str(exc))


def save(payload: dict, data_dir=None) -> Snapshot:
    mode = payload.get('mode', 'auto')
    if mode not in MODES:
        raise ModelConfigError('不支持的模型执行方式。')
    base = validate_base_url(str(payload.get('base_url') or ''))
    model = str(payload.get('model') or '').strip()
    key = str(payload.get('api_key') or '').strip()
    if len(model) > 200 or any(ord(c) < 32 for c in model):
        raise ModelConfigError('模型名称不合法。')
    if len(key) > 16000 or any(ord(c) < 32 for c in key):
        raise ModelConfigError('API Key 格式不合法。')
    try:
        old = _read(data_dir)
    except ModelConfigError:
        if key or payload.get('clear_key'):
            old = None
        else:
            raise ModelConfigError('配置文件损坏；请重新输入 API Key 或勾选清除密钥后保存。') from None
    if payload.get('clear_key'):
        encrypted = None
    elif key:
        encrypted = protect(key)
    elif old is not None:
        encrypted = old.get('key_ciphertext')
    else:
        inherited = os.getenv('LLM_API_KEY') or os.getenv('OPENAI_API_KEY') or ''
        encrypted = protect(inherited) if inherited else None
    value = {'schema_version': 1, 'mode': mode, 'base_url': base, 'model': model,
             'key_ciphertext': encrypted, 'key_storage': 'windows_dpapi_current_user',
             'updated_at': datetime.now(timezone.utc).isoformat()}
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', prefix='model-config-', suffix='.tmp', dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return snapshot(data_dir)
