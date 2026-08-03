"""Shared abstractions and helpers for the multi-provider LLM rotation chain."""

from __future__ import annotations

import json
import math
from abc import ABC, abstractmethod
from typing import Any, Final

from google.api_core.exceptions import ResourceExhausted
from pydantic import ValidationError

from models.schemas import ActionEnum, MessageTypeEnum, RoutingDecision
from utils.logger import get_logger

_RATE_LIMIT_INDICATORS: Final[tuple[str, ...]] = (
    "429",
    "rate limit",
    "quota",
    "resource exhausted",
    "too many requests",
)

_DEFAULT_CONFIDENCE: Final[float] = 0.5


def _clamp_confidence(value: Any) -> float:
    """Coerce an LLM-supplied confidence into the 0..1 range.

    Returns ``_DEFAULT_CONFIDENCE`` when the value is missing, boolean, or
    non-numeric so a single malformed field cannot burn the whole provider
    rotation chain and exhaust API quota.
    """
    if isinstance(value, bool) or value is None:
        return _DEFAULT_CONFIDENCE
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return _DEFAULT_CONFIDENCE
    if math.isnan(numeric):
        return _DEFAULT_CONFIDENCE
    return max(0.0, min(numeric, 1.0))


def is_rate_limit_error(exc: Exception) -> bool:
    """Return True when the exception signals a rate limit or quota error (429).

    Detects via exception class, HTTP status code, or message text so the rotation
    chain always advances past the current attempt on any 429/quota-shaped error,
    regardless of which provider SDK surfaced it.
    """
    if isinstance(exc, ResourceExhausted):
        return True
    if getattr(exc, "status_code", None) == 429:
        return True
    message = str(exc).lower()
    return any(indicator in message for indicator in _RATE_LIMIT_INDICATORS)


def parse_routing_decision(
    response_text: str,
    message_id: str,
    logger=None,
) -> RoutingDecision:
    """Parse model JSON output into a validated RoutingDecision, defensively fixing invalid enums."""
    cleaned = response_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

    payload: dict[str, Any] = json.loads(cleaned)
    payload.setdefault("message_id", message_id)
    payload.setdefault("evidence_message_ids", "none")
    payload.setdefault("reason", "No reason provided by LLM")

    raw_confidence = payload.get("confidence")
    clamped_confidence = _clamp_confidence(raw_confidence)
    if clamped_confidence != raw_confidence and logger is not None:
        logger.debug(
            "Normalized confidence for message '%s' from %r to %.3f",
            message_id,
            raw_confidence,
            clamped_confidence,
        )
    payload["confidence"] = clamped_confidence

    valid_message_types = {t.value for t in MessageTypeEnum}
    if payload.get("message_type") not in valid_message_types:
        payload["message_type"] = MessageTypeEnum.UNKNOWN.value

    valid_actions = {a.value for a in ActionEnum}
    if payload.get("action") not in valid_actions:
        payload["action"] = ActionEnum.DIGEST.value

    try:
        return RoutingDecision.model_validate(payload)
    except ValidationError as exc:
        if logger is not None:
            logger.warning(
                "Pydantic validation adjustment failed for %s: %s. Using fallback.",
                message_id,
                exc,
            )
        raise


class ProviderAdapter(ABC):
    """Uniform interface for a chat-completions provider.

    The rotation router depends only on this abstraction (dependency inversion), and
    new providers can be added without modifying existing adapters (open/closed).
    """

    name: str = "provider"

    def __init__(
        self,
        api_keys: list[str],
        model_ids: list[str],
        logger=None,
        escalate_on_any_error: bool = False,
    ) -> None:
        self._api_keys = [key for key in api_keys if key and key.strip()]
        self._model_ids = [model for model in model_ids if model and model.strip()]
        self._logger = logger if logger is not None else get_logger(__name__)
        self._escalate_on_any_error = escalate_on_any_error

    def candidate_specs(self) -> list[tuple[str, str]]:
        """Return (model_id, api_key) attempts, rotating across every key per model."""
        return [
            (model_id, api_key)
            for model_id in self._model_ids
            for api_key in self._api_keys
        ]

    @abstractmethod
    def generate(
        self,
        model_id: str,
        api_key: str,
        prompt_text: str,
        media_path: str | None,
        message_id: str,
    ) -> RoutingDecision:
        """Call the provider once for a routing decision; raise on failure to rotate forward."""
