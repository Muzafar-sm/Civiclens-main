"""Application-level errors for the document analysis engine.

Provider failures continue to use ``app.ai.providers.base`` exceptions.
These types cover orchestration, preparation, limits, and evidence policy.
"""

from __future__ import annotations


class AnalysisError(Exception):
    """Base error for document analysis orchestration failures."""


class EmptyDocumentError(AnalysisError):
    """Raised when the input text is missing or whitespace-only."""


class InvalidPreparedTextError(AnalysisError):
    """Raised when prepared text is unusable after normalization."""


class AnalysisLimitExceededError(AnalysisError):
    """Raised when the document exceeds configured analysis limits.

    The engine never silently analyses only a prefix of the document.
    """


class AnalysisConfigurationError(AnalysisError):
    """Raised when analysis settings are inconsistent or unusable."""


class EvidencePolicyError(AnalysisError):
    """Raised when evidence failures make a trustworthy result impossible."""
