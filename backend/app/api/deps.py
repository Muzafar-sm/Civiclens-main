"""FastAPI dependencies for provider and analysis service injection.

OpenAI clients are created lazily inside the provider on first use.
Missing API keys do not prevent application startup.
"""

from __future__ import annotations

from fastapi import Depends

from app.ai.providers.base import AnalysisProvider
from app.ai.providers.openai_provider import OpenAIAnalysisProvider
from app.ai.services.analysis_service import DocumentAnalysisService
from app.core.config import Settings, get_settings


def get_analysis_settings() -> Settings:
    return get_settings()


def get_analysis_provider(
    settings: Settings = Depends(get_analysis_settings),
) -> AnalysisProvider:
    return OpenAIAnalysisProvider(settings)


def get_document_analysis_service(
    provider: AnalysisProvider = Depends(get_analysis_provider),
    settings: Settings = Depends(get_analysis_settings),
) -> DocumentAnalysisService:
    return DocumentAnalysisService(provider=provider, settings=settings)
