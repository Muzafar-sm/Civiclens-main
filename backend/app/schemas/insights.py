"""Response models for document analysis insights."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

AnalysisStatus = Literal["processing", "completed", "failed"]


class InsightHistoryItem(BaseModel):
    """History listing entry without large structured payloads."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    analysis_status: AnalysisStatus
    provider: Optional[str] = None
    model_name: Optional[str] = None
    prompt_version: Optional[str] = None
    input_hash: Optional[str] = None
    generated_at: datetime
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    summary: Optional[str] = None


class InsightHistoryResponse(BaseModel):
    document_id: int
    items: list[InsightHistoryItem] = Field(default_factory=list)


class InsightDetailResponse(BaseModel):
    """Single analysis record, including structured result when completed."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    document_id: int
    analysis_status: AnalysisStatus
    provider: Optional[str] = None
    model_name: Optional[str] = None
    prompt_version: Optional[str] = None
    input_hash: Optional[str] = None
    generated_at: datetime
    completed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    summary: Optional[str] = None
    result_json: Optional[dict[str, Any]] = None
