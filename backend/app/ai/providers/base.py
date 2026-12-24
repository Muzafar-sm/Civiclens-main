"""Provider-independent analysis interface and application-level exceptions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.ai.schemas.analysis import AnalysisResult
from app.ai.schemas.answer import DraftAnswer


class ProviderError(Exception):
    """Base error for analysis provider failures."""


class ProviderConfigurationError(ProviderError):
    """Raised when required provider configuration is missing or invalid."""


class ProviderAuthenticationError(ProviderError):
    """Raised when the provider rejects credentials."""


class ProviderTimeoutError(ProviderError):
    """Raised when the provider request times out."""


class ProviderRequestError(ProviderError):
    """Raised for non-auth, non-timeout API or transport failures."""


class ProviderTransientError(ProviderRequestError):
    """The provider rejected the call without doing the work (429 or 5xx)."""


class ProviderInvalidResponseError(ProviderError):
    """Raised when the provider returns data that fails schema validation."""


class ProviderIncompleteResponseError(ProviderError):
    """Raised when the provider refuses or returns an incomplete response."""


@dataclass(frozen=True)
class AnalysisRequest:
    """One provider call.

    ``instructions`` is written by CivicLens. ``text`` comes from an uploaded
    document and is untrusted: providers must send it as data in a separate
    message, never joined to the instructions.
    """

    text: str
    instructions: str = ""


class AnalysisProvider(ABC):
    """Contract for document analysis backends."""

    # Totals over this instance's calls. The worker builds one per job.
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Stable provider identifier, for example ``openai``."""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """Model identifier configured for this provider instance."""

    @abstractmethod
    def analyze(self, request: AnalysisRequest) -> AnalysisResult:
        """Run analysis and return a validated structured result."""

    def answer(self, request: AnalysisRequest) -> DraftAnswer:
        """Answer a question from passages. The result is not verified yet."""
        raise NotImplementedError(f"{self.provider_name} cannot answer questions")
