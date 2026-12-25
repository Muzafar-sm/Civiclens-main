"""Provider-independent structured document analysis response models."""

from __future__ import annotations

from functools import lru_cache

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KeyFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    supporting_evidence: str = Field(
        min_length=1,
        description="Exact quotation from the extracted document text.",
    )
    source_location: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("title", "description", "supporting_evidence")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty or whitespace")
        return text


class EntityMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    entity_type: str = Field(min_length=1)
    description: str | None = None

    @field_validator("name", "entity_type")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty or whitespace")
        return text

    @field_validator("description")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None


class DateOrFigure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1)
    label: str = Field(min_length=1)
    context: str = Field(min_length=1)
    source_evidence: str = Field(min_length=1)

    @field_validator("value", "label", "context", "source_evidence")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty or whitespace")
        return text


class AnalysisResult(BaseModel):
    """Validated structured analysis returned by any analysis provider."""

    model_config = ConfigDict(extra="forbid")

    executive_summary: str = Field(min_length=1)
    key_findings: list[KeyFinding]
    entities: list[EntityMention] = Field(default_factory=list)
    important_dates_and_figures: list[DateOrFigure] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)

    @field_validator("executive_summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be empty or whitespace")
        return text

    @field_validator("topics")
    @classmethod
    def normalize_topics(cls, value: list[str]) -> list[str]:
        topics: list[str] = []
        for item in value:
            text = item.strip()
            if not text:
                raise ValueError("topics must not contain empty strings")
            topics.append(text)
        return topics


@lru_cache
def limited_analysis(max_items: int) -> type[AnalysisResult]:
    """``AnalysisResult`` whose JSON schema caps each list. 0 means no cap."""
    if not max_items:
        return AnalysisResult

    class LimitedAnalysisResult(AnalysisResult):
        key_findings: list[KeyFinding] = Field(max_length=max_items)
        entities: list[EntityMention] = Field(max_length=max_items)
        important_dates_and_figures: list[DateOrFigure] = Field(max_length=max_items)
        topics: list[str] = Field(max_length=max_items)

    return LimitedAnalysisResult
