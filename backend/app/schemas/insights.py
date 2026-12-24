"""Response models for document analysis insights."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

# Document and insight times are stored as naive server-local time. Browsers read
# an ISO string without an offset as their own local time, so send the offset.
ServerTime = Annotated[datetime, PlainSerializer(lambda v: v.astimezone().isoformat())]

AnalysisStatus = Literal[
    "queued", "processing", "completed", "failed", "cancelled"
]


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
    generated_at: ServerTime
    completed_at: Optional[ServerTime] = None
    error_message: Optional[str] = None
    summary: Optional[str] = None
    attempts: int = 0
    progress_done: Optional[int] = None
    progress_total: Optional[int] = None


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
    generated_at: ServerTime
    completed_at: Optional[ServerTime] = None
    error_message: Optional[str] = None
    summary: Optional[str] = None
    attempts: int = 0
    progress_done: Optional[int] = None
    progress_total: Optional[int] = None
    result_json: Optional[dict[str, Any]] = None
