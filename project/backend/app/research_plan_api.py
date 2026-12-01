"""Reviewable research-plan CRUD and asynchronous natural-language planning."""
import json
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import research_plan as plans, settings

router = APIRouter(prefix='/api/research-plan', tags=['research-plan'])


class SuggestRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    text: str = Field(min_length=1, max_length=6000)
    idempotency_key: str = Field(min_length=8, max_length=200)


@router.get('')
def get_plan(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return plans.get_plan(request.app.state.store)


@router.put('')
def put_plan(request: Request, payload: plans.PlanInput, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    try:
        return plans.save_plan(request.app.state.store, payload.model_dump())
    except plans.PlanError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.post('/suggest')
def suggest(request: Request, payload: SuggestRequest):
    text = payload.text.strip()
    if not text or any(ord(c) < 32 and c not in '\n\t' for c in text):
        raise HTTPException(422, '请输入有效的研究需求。')
    store = request.app.state.store
    # Store.create_job must also compare planning_text atomically (composition root).
    with store.connect() as db:
        previous = db.execute('SELECT request FROM jobs WHERE idempotency_key=?', (payload.idempotency_key,)).fetchone()
        active = db.execute("SELECT request FROM jobs WHERE report_date=? AND status IN ('queued','running')", (settings.today(),)).fetchone()
    for row in (previous, active):
        if row:
            original = json.loads(row['request'])
            if original.get('kind') == 'planning' and original.get('planning_text') != text:
                raise HTTPException(409, '该幂等键或日期已有不同的研究方案任务。')
    try:
        job, reused, _ = store.create_job({'report_date': settings.today(), 'kind': 'planning', 'paper_id': None, 'refresh': False, 'idempotency_key': payload.idempotency_key, 'planning_text': text})
    except ValueError:
        raise HTTPException(409, '任务冲突，请等待已有任务结束或使用新的幂等键。') from None
    return JSONResponse({'job_id': job['id'], 'job': job, 'reused': reused}, status_code=200 if reused else 202)
