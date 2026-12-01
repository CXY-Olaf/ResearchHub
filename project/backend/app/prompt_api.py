"""HTTP adapter for prompt templates; imported by the application composition root."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from . import prompt_templates as templates

router = APIRouter(prefix='/api/prompt-templates', tags=['prompt-templates'])
Feature = Literal['screen', 'classify', 'deep_read', 'verify', 'synthesize']


class CreateTemplate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=templates.MAX_NAME)
    feature: Feature
    body: str = Field(min_length=1, max_length=templates.MAX_BODY)
    description: str = Field(default='', max_length=templates.MAX_DESCRIPTION)


class UpdateTemplate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=templates.MAX_NAME)
    body: str = Field(min_length=1, max_length=templates.MAX_BODY)
    expected_version: int = Field(ge=1, strict=True)
    description: str | None = Field(default=None, max_length=templates.MAX_DESCRIPTION)
    feature: Feature | None = None


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    template_id: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=1, strict=True)
    enabled: StrictBool
    confirmed: StrictBool


class EnableAll(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmed: StrictBool


def _call(request, operation, *args, **kwargs):
    try:
        return operation(request.app.state.store, *args, **kwargs)
    except templates.TemplateError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.get('')
def get_catalog(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return _call(request, templates.catalog)


@router.post('', status_code=201)
def create(request: Request, payload: CreateTemplate):
    return _call(request, templates.create_template, **payload.model_dump())


@router.put('/enable-all')
def enable_all(request: Request, payload: EnableAll):
    return _call(request, templates.enable_all, payload.confirmed)


@router.put('/bindings/{feature}')
def bind(request: Request, feature: Feature, payload: Binding):
    return _call(request, templates.bind_template, feature, **payload.model_dump())


@router.get('/{template_id}/versions')
def versions(request: Request, template_id: str):
    return _call(request, templates.list_versions, template_id)


@router.get('/{template_id}')
def get(request: Request, template_id: str, version: int | None = Query(default=None, ge=1)):
    return _call(request, templates.get_template, template_id, version)


@router.put('/{template_id}')
def update(request: Request, template_id: str, payload: UpdateTemplate):
    return _call(request, templates.update_template, template_id, **payload.model_dump())


@router.delete('/{template_id}')
def delete(request: Request, template_id: str):
    return _call(request, templates.delete_template, template_id)
