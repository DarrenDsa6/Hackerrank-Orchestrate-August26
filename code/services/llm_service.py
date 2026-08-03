"""LLM router service orchestrating a strict, modality-aware multi-provider rotation chain."""

from __future__ import annotations

import json
from typing import Final

from google.api_core import exceptions as errors

from config.settings import Config
from core.prompts import get_routing_system_prompt
from models.schemas import ActionEnum, MessageTypeEnum, RoutingDecision
from services.providers import (
    OPENROUTER_IMAGE_MODELS,
    GeminiProvider,
    GroqProvider,
    OpenRouterProvider,
    ProviderAdapter,
    is_rate_limit_error,
)
from utils.decorators import with_retry
from utils.logger import get_logger

_FALLBACK_REASON: Final[str] = "Fallback due to LLM processing failure"

_VOICE_MEDIA_TYPE: Final[str] = "voice"
_IMAGE_MEDIA_TYPE: Final[str] = "image"


class ProviderRotationRouter:
    """Iterates a provider chain and its key pools, switching instantly past 429/quota errors.

    Providers are supplied per request so the same stateless router serves any modality.
    On any rate-limit or quota error it logs a warning and advances immediately to the next
    key or provider. Providers flagged ``escalate_on_any_error`` escalate to the next
    provider on any failure, keeping batches alive without crashing. Other non-rate-limit
    failures re-raise right away. When every attempt in the chain fails, the last error is
    re-raised so the outer handler returns the digest fallback.
    """

    def __init__(self) -> None:
        self._logger = get_logger(__name__)

    def route(
        self,
        adapters: list[ProviderAdapter],
        prompt_text: str,
        media_path: str | None,
        message_id: str,
    ) -> RoutingDecision:
        last_error: Exception | None = None
        for adapter in adapters:
            for model_id, api_key in adapter.candidate_specs():
                try:
                    return adapter.generate(
                        model_id,
                        api_key,
                        prompt_text,
                        media_path,
                        message_id,
                    )
                except (Exception, errors.GoogleAPIError) as exc:
                    if is_rate_limit_error(exc):
                        last_error = exc
                        self._logger.warning(
                            "Provider '%s' model '%s' hit a rate limit or quota error for message '%s': %s. "
                            "Rotating to the next key.",
                            adapter.name,
                            model_id,
                            message_id,
                            exc,
                        )
                        continue
                    if getattr(adapter, "_escalate_on_any_error", False):
                        last_error = exc
                        self._logger.warning(
                            "Provider '%s' model '%s' failed for message '%s': %s. "
                            "Escalating to the next provider in the chain.",
                            adapter.name,
                            model_id,
                            message_id,
                            exc,
                        )
                        break
                    raise
        if last_error is not None:
            raise last_error
        raise errors.GoogleAPIError(
            "No provider adapters or API keys are configured for this message modality."
        )


class LLMService:
    """Facade that composes provider adapters into strict modality-aware chains for routing.

    Voice messages route directly to Gemini. Image messages route through OpenRouter
    (escalating to Gemini on any failure). Text messages follow Groq -> OpenRouter -> Gemini.
    """

    def __init__(self, config: Config) -> None:
        self._logger = get_logger(__name__)
        self._config = config
        self._router = ProviderRotationRouter()

    def _adapters_for(self, context_payload: dict) -> list[ProviderAdapter]:
        """Return the strict provider chain mandated for the message modality."""
        config = self._config
        media_type = self._media_type(context_payload)
        if media_type == _VOICE_MEDIA_TYPE:
            return [
                GeminiProvider(
                    config.gemini_keys,
                    config.gemini_model_chain,
                    logger=self._logger,
                ),
            ]
        if media_type == _IMAGE_MEDIA_TYPE:
            return [
                OpenRouterProvider(
                    config.openrouter_keys,
                    model_ids=list(OPENROUTER_IMAGE_MODELS),
                    logger=self._logger,
                    escalate_on_any_error=True,
                ),
                GeminiProvider(
                    config.gemini_keys,
                    config.gemini_model_chain,
                    logger=self._logger,
                ),
            ]
        return [
            GroqProvider(config.groq_keys, logger=self._logger),
            OpenRouterProvider(config.openrouter_keys, logger=self._logger),
            GeminiProvider(
                config.gemini_keys,
                config.gemini_model_chain,
                logger=self._logger,
            ),
        ]

    @staticmethod
    def _media_type(context_payload: dict) -> str:
        """Return the message's media type, or an empty string for text-only messages."""
        message = context_payload.get("message")
        media_type = message.get("media_type") if isinstance(message, dict) else ""
        return media_type if isinstance(media_type, str) else ""

    def route_message(
        self,
        context_payload: dict,
        constraint: str | None = None,
    ) -> RoutingDecision:
        """Route a single message through the LLM, returning a safe fallback decision on failure."""
        message = context_payload.get("message")
        message_id = (
            message.get("message_id", "unknown") if isinstance(message, dict) else "unknown"
        )
        try:
            return self._route_with_llm(context_payload, constraint, message_id)
        except Exception as exc:
            self._logger.error(
                "LLM routing failed for message '%s' after retries: %s",
                message_id,
                exc,
            )
            return self._build_fallback_decision(message_id)

    @with_retry(max_retries=3, delay_seconds=2)
    def _route_with_llm(
        self,
        context_payload: dict,
        constraint: str | None,
        message_id: str,
    ) -> RoutingDecision:
        """Rotate through the modality-aware provider chain until success or full exhaustion."""
        system_prompt = get_routing_system_prompt(constraint)
        prompt_text = self._build_prompt_text(context_payload, system_prompt)
        media_path = context_payload.get("media_path")
        adapters = self._adapters_for(context_payload)
        return self._router.route(adapters, prompt_text, media_path, message_id)

    @staticmethod
    def _build_prompt_text(context_payload: dict, system_prompt: str) -> str:
        """Serialize the routing context into the user-facing prompt handed to every provider."""
        context_json = json.dumps(context_payload, default=str)
        return (
            f"{system_prompt}\n\n"
            f"Routing context payload (JSON):\n{context_json}\n\n"
            "Return a single JSON object matching the routing decision schema."
        )

    @staticmethod
    def _build_fallback_decision(message_id: str) -> RoutingDecision:
        """Return a conservative digest decision when the LLM cannot produce a routing decision."""
        return RoutingDecision(
            message_id=message_id,
            action=ActionEnum.DIGEST,
            message_type=MessageTypeEnum.UNKNOWN,
            reason=_FALLBACK_REASON,
            confidence=0.3,
            evidence_message_ids="none",
        )
