from dataclasses import dataclass
from typing import Any, Protocol

from screening.schemas import AIScreeningResult


class AIProviderError(Exception):
    """Base error raised by AI screening providers."""


class RetryableAIError(AIProviderError):
    """Transient failure (rate limit, timeout, 5xx) that Celery should retry."""


class PermanentAIError(AIProviderError):
    """Non-retryable failure (missing key, invalid request, schema rejection)."""


@dataclass(frozen=True)
class ScreeningPromptInput:
    system_instruction: str
    user_prompt: str
    prompt_version: str


class AIProvider(Protocol):
    model_name: str

    def evaluate_cv(
        self,
        prompt_input: ScreeningPromptInput,
    ) -> tuple[AIScreeningResult, dict[str, Any]]: ...
