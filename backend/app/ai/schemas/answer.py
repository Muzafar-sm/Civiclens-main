"""What a provider returns for a question, before anything is verified."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passage: int = Field(description="Number of the passage that is quoted.")
    quote: str = Field(description="Words copied exactly from that passage.")


class Statement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    citations: list[Citation]


class DraftAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statements: list[Statement] = Field(
        description="Empty when the passages do not answer the question."
    )
