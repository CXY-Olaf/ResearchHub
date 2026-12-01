"""Local webpage controls for the owning desktop process, never arbitrary commands."""
import hmac
import json
import os
from pathlib import Path
from typing import Literal
import uuid

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, StrictBool

from .settings import atomic_json, now

router = APIRouter(prefix='/api/desktop-control', tags=['desktop'])
COMMAND_FILE = 'desktop-control.json'


def read_command(directory, instance, token):
    if not instance or not token:
        return None
    try:
        value = json.loads((Path(directory) / COMMAND_FILE).read_text(encoding='utf-8'))
        if value.get('instance') == instance and hmac.compare_digest(str(value.get('token', '')), token) and value.get('action') in ('restart', 'quit'):
            return value['action']
    except (OSError, ValueError, TypeError):
        pass
    return None


def pending(directory):
    return read_command(directory, os.getenv('RESEARCH_DESKTOP_INSTANCE', ''), os.getenv('RESEARCH_DESKTOP_CONTROL_TOKEN', ''))


class ControlRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['restart', 'quit']
    confirmed: StrictBool
    token: str


@router.get('')
def state(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    token = os.getenv('RESEARCH_DESKTOP_CONTROL_TOKEN', '')
    instance = os.getenv('RESEARCH_DESKTOP_INSTANCE', '')
    available = bool(token and instance)
    return {'available': available, 'instance': instance if available else None,
            'token': token if available else None, 'pending': pending(request.app.state.store.root)}


@router.post('', status_code=202)
def control(request: Request, payload: ControlRequest):
    token = os.getenv('RESEARCH_DESKTOP_CONTROL_TOKEN', '')
    instance = os.getenv('RESEARCH_DESKTOP_INSTANCE', '')
    if not token or not instance:
        raise HTTPException(409, '当前不是桌面程序，请在运行服务的终端停止。')
    if not hmac.compare_digest(payload.token, token):
        raise HTTPException(403, '页面已过期，请刷新后重试。')
    if payload.confirmed is not True:
        raise HTTPException(422, '请先确认操作。')
    with request.app.state.store.connect(True) as db:
        from .report_pdf import is_busy
        if is_busy(request.app.state.store.root):
            raise HTTPException(409, '正在准备粗读 PDF，请下载完成后再退出或重启。')
        if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1").fetchone():
            raise HTTPException(409, '有任务正在运行，请先完成或在“任务与来源”取消后再操作。')
        previous = pending(request.app.state.store.root)
        if previous and previous != payload.action:
            raise HTTPException(409, '程序正在处理另一项重启或退出操作。')
        atomic_json(request.app.state.store.root / COMMAND_FILE, {
            'instance': instance, 'token': token, 'action': payload.action,
            'request_id': uuid.uuid4().hex, 'requested_at': now(),
        })
    return {'accepted': True, 'action': payload.action, 'instance': instance}
