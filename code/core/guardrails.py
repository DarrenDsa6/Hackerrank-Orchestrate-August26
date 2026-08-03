"""Pre-LLM guardrails: deterministic circuit breakers that bypass the LLM for obvious cases."""

from __future__ import annotations

import re
import string
from typing import Final
from urllib.parse import urlparse

from models.schemas import ActionEnum, IncomingMessage, MessageTypeEnum, RoutingDecision

_URL_PATTERN: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>'\"]+|www\.[^\s<>'\"]+")
_BUSINESS_SCAM_REASON: Final[str] = "Suspicious domain mimicking official brand."
_GROUP_MUTE_REASON: Final[str] = "User has explicitly muted this group."
_GREETING_REASON: Final[str] = "Deterministic greeting filter"
_PROMOTION_REASON: Final[str] = "Deterministic promotion filter"

_GREETING_MAX_TEXT_LENGTH: Final[int] = 15
_GREETING_CONFIDENCE: Final[float] = 0.95
_PROMOTION_CONFIDENCE: Final[float] = 0.90
_GREETING_WORDS: Final[frozenset[str]] = frozenset(
    {"hi", "hello", "thanks", "thank", "gm", "hey", "yo", "you"}
)
_PROMOTION_INDICATORS: Final[tuple[str, ...]] = (
    "discount",
    "offer expires",
    "click here to claim",
    "limited time",
    "act now",
    "buy now",
)


class GuardrailService:
    """Deterministic pre-LLM checks that short-circuit routing for obvious scenarios."""

    NOTIFICATION_FATIGUE_THRESHOLD: Final[int] = 10
    MAX_ACTION_DIGEST: Final[str] = "MAX_ACTION_DIGEST"

    def check_business_scam(
        self,
        message: IncomingMessage,
        business_context: dict | None,
    ) -> RoutingDecision | None:
        """Return a mute/scam decision when an unverified business uses a non-official domain."""
        if message.conversation_type != "business" or not business_context:
            return None
        if business_context.get("verified"):
            return None

        official_domain = str(business_context.get("official_domain", "")).strip().lower()
        if not official_domain:
            return None

        for raw_url in _URL_PATTERN.findall(message.message_text):
            domain = self._extract_url_domain(raw_url)
            if domain is not None and domain != official_domain:
                return RoutingDecision(
                    message_id=message.message_id,
                    action=ActionEnum.MUTE,
                    message_type=MessageTypeEnum.SCAM,
                    reason=_BUSINESS_SCAM_REASON,
                    confidence=1.0,
                    evidence_message_ids="none",
                )
        return None

    def check_explicit_group_mute(
        self,
        message: IncomingMessage,
        group_member_context: dict | None,
    ) -> RoutingDecision | None:
        """Return a mute decision when a user muted a group and no direct mention is present."""
        if message.conversation_type != "group" or not group_member_context:
            return None
        if not group_member_context.get("group_muted_by_user"):
            return None
        if "@" in message.message_text:
            return None
        return RoutingDecision(
            message_id=message.message_id,
            action=ActionEnum.MUTE,
            message_type=MessageTypeEnum.UNKNOWN,
            reason=_GROUP_MUTE_REASON,
            confidence=1.0,
            evidence_message_ids="none",
        )

    def check_notification_fatigue(self, daily_summary_context: dict | None) -> str | None:
        """Return the MAX_ACTION_DIGEST constraint when dismissals exceed the fatigue threshold."""
        if not daily_summary_context:
            return None
        dismissed = int(daily_summary_context.get("notifications_dismissed", 0) or 0)
        if dismissed > self.NOTIFICATION_FATIGUE_THRESHOLD:
            return self.MAX_ACTION_DIGEST
        return None

    def check_deterministic_intent(self, message: IncomingMessage) -> RoutingDecision | None:
        """Return a deterministic decision for obvious greetings or promotional spam."""
        text = (message.message_text or "").strip()
        if not text:
            return None
        if self._matches_greeting(text):
            return RoutingDecision(
                message_id=message.message_id,
                action=ActionEnum.MUTE,
                message_type=MessageTypeEnum.GREETING,
                reason=_GREETING_REASON,
                confidence=_GREETING_CONFIDENCE,
                evidence_message_ids="none",
            )
        if self._matches_promotion(text):
            return RoutingDecision(
                message_id=message.message_id,
                action=ActionEnum.MUTE,
                message_type=MessageTypeEnum.PROMOTION,
                reason=_PROMOTION_REASON,
                confidence=_PROMOTION_CONFIDENCE,
                evidence_message_ids="none",
            )
        return None

    def _matches_greeting(self, text: str) -> bool:
        """Return True when a short message consists solely of greeting words."""
        normalized = text.strip().lower()
        if not normalized or len(normalized) >= _GREETING_MAX_TEXT_LENGTH:
            return False
        tokens = [token.strip(string.punctuation) for token in normalized.split()]
        tokens = [token for token in tokens if token]
        return bool(tokens) and all(token in _GREETING_WORDS for token in tokens)

    def _matches_promotion(self, text: str) -> bool:
        """Return True when the message contains a clear promotional indicator."""
        lowered = text.lower()
        return any(indicator in lowered for indicator in _PROMOTION_INDICATORS)

    @staticmethod
    def _extract_url_domain(raw_url: str) -> str | None:
        """Return the lowercased host from a URL string, or None when parsing fails."""
        candidate = raw_url.strip()
        if not candidate.lower().startswith(("http://", "https://")):
            candidate = "https://" + candidate
        host = urlparse(candidate).hostname
        return host.lower() if host else None
