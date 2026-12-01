from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class JobRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    report_date: date | None = None
    idempotency_key: str = Field(min_length=8, max_length=160, pattern=r'^[A-Za-z0-9_.:-]+$')
    refresh: bool = False
    kind: Literal['daily', 'historical', 'reading', 'planning', 'document'] = 'daily'
    paper_id: str | None = Field(default=None, pattern=r'^paper_[a-f0-9]{24}$')
    planning_text: str | None = Field(default=None, max_length=6000)
    document_kind: Literal['explanation', 'translation', 'slides'] | None = None
    document_template_id: str | None = Field(default=None, max_length=100)
    document_template_version: int | None = Field(default=None, ge=1)
    history_days: int | None = Field(default=None, ge=7, le=365, strict=True)


class AnnotationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reading_status: Literal['unread', 'read', 'favorite', 'irrelevant', 'later'] | None = None
    notes: str | None = Field(default=None, max_length=30000)
    manual_tags: dict[str, list[str]] | None = None


class ReadingRequest(BaseModel):
    idempotency_key: str = Field(min_length=8, max_length=160, pattern=r'^[A-Za-z0-9_.:-]+$')


class SettingsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preferences: dict | None = None
    saved_views: list[dict] | None = Field(default=None, max_length=30)


class JobResponse(BaseModel):
    model_config = ConfigDict(extra='allow')
    id: str
    report_date: str
    status: str
    stage: str
    events: list[dict] = []


class JobCreationResponse(BaseModel):
    job_id: str
    job: JobResponse
    reused: bool
    report: dict | None = None
