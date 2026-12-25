import json
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from core.config import get_settings
from screening.ai.base import (
    AIProvider,
    PermanentAIError,
    RetryableAIError,
    ScreeningPromptInput,
)
from screening.schemas import AIScreeningResult


class GeminiProvider:
    """Google Gemini adapter implementing AIProvider with structured JSON output."""

    def __init__(self, *, api_key: str, model_name: str = "gemini-3.5-flash-lite") -> None:
        if not api_key.strip():
            raise PermanentAIError("GEMINI_API_KEY is not configured.")
        self.model_name = model_name
        self._client = genai.Client(api_key=api_key)

    def evaluate_cv(
        self,
        prompt_input: ScreeningPromptInput,
    ) -> tuple[AIScreeningResult, dict[str, Any]]:
        try:
            response = self._client.models.generate_content(
                model=self.model_name,
                contents=prompt_input.user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=prompt_input.system_instruction,
                    response_mime_type="application/json",
                    response_schema=AIScreeningResult,
                    temperature=0.1,
                ),
            )
        except genai_errors.APIError as exc:
            status_code = getattr(exc, "code", None) or 0
            if status_code in (429, 500, 502, 503, 504):
                raise RetryableAIError(f"Gemini transient error ({status_code}).") from exc
            raise PermanentAIError(f"Gemini API error ({status_code}).") from exc
        except Exception as exc:
            raise RetryableAIError(f"Gemini request failed: {type(exc).__name__}") from exc

        raw_text = response.text or ""
        try:
            raw_payload = json.loads(raw_text)
        except ValueError as exc:
            raise RetryableAIError("Gemini returned invalid JSON.") from exc

        try:
            validated = AIScreeningResult.model_validate(raw_payload)
        except ValidationError as exc:
            raise PermanentAIError(f"Gemini output failed schema validation: {exc}") from exc

        return validated, raw_payload


def get_ai_provider() -> AIProvider:
    settings = get_settings()
    return GeminiProvider(api_key=settings.gemini_api_key, model_name=settings.gemini_model)
