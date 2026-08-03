"""Context engineering engine that assembles rich payloads for the LLM router."""

from __future__ import annotations

from datetime import datetime

from models.schemas import IncomingMessage
from services.data_service import DataService
from services.media_service import MediaService

_QUIET_HOURS_SEPARATOR: str = "-"


class ContextBuilder:
    """Builds a unified, LLM-ready context payload for a single incoming message."""

    def __init__(self, data_service: DataService, media_service: MediaService) -> None:
        """Store the data and media services used to fetch context and media paths."""
        self._data_service = data_service
        self._media_service = media_service

    def build_message_context(self, message: IncomingMessage) -> dict:
        """Assemble and return the unified context payload for an incoming message."""
        user_context = self._data_service.get_user_context(message.user_id)
        conversation_partner, relationship = self._fetch_partner_context(message)
        media_path = self._fetch_media_path(message)
        precomputed_signals = self._build_precomputed_signals(message, user_context)
        return {
            "message": message.model_dump(),
            "user": user_context,
            "conversation_partner": conversation_partner,
            "relationship": relationship,
            "media_path": media_path,
            "precomputed_signals": precomputed_signals,
        }

    def _fetch_partner_context(self, message: IncomingMessage) -> tuple[dict | None, dict | None]:
        """Return the conversation-partner and relationship contexts for the message."""
        if message.conversation_type == "group":
            group_context = (
                self._data_service.get_group_context(message.group_id)
                if message.group_id
                else None
            )
            relationship = (
                self._data_service.get_user_group_relationship(message.user_id, message.group_id)
                if message.group_id
                else None
            )
            return group_context, relationship
        if message.conversation_type == "business":
            business_context = (
                self._data_service.get_business_context(message.business_id)
                if message.business_id
                else None
            )
            return business_context, None
        return None, None

    def _fetch_media_path(self, message: IncomingMessage) -> str | None:
        """Return the validated media path when the message references media."""
        if message.media_id and message.media_type:
            return self._media_service.get_media_path(message.media_type, message.media_id)
        return None

    def _build_precomputed_signals(
        self,
        message: IncomingMessage,
        user_context: dict | None,
    ) -> dict:
        """Return deterministic behavioural signals precomputed before the LLM call."""
        return {
            "is_during_quiet_hours": self._is_during_quiet_hours(
                message.created_at, user_context
            ),
            "historical_engagement": self._data_service.get_user_engagement_summary(
                message.user_id
            ),
        }

    def _is_during_quiet_hours(self, created_at: str, user_context: dict | None) -> bool:
        """Return True when the message time falls inside the user's quiet-hours window."""
        if user_context is None:
            return False
        parsed_time = self._parse_datetime(created_at)
        window = self._parse_quiet_hours_window(user_context.get("do_not_disturb_window"))
        if parsed_time is None or window is None:
            return False
        start_minutes, end_minutes = window
        current_minutes = parsed_time.hour * 60 + parsed_time.minute
        return self._is_within_window(current_minutes, start_minutes, end_minutes)

    @staticmethod
    def _parse_quiet_hours_window(raw_window: str | None) -> tuple[int, int] | None:
        """Parse an 'HH:MM-HH:MM' string into a (start, end) minute-of-day tuple, or None."""
        if not raw_window:
            return None
        parts = raw_window.split(_QUIET_HOURS_SEPARATOR)
        if len(parts) != 2:
            return None
        try:
            start_hour, start_minute = (int(part) for part in parts[0].split(":"))
            end_hour, end_minute = (int(part) for part in parts[1].split(":"))
        except ValueError:
            return None
        return start_hour * 60 + start_minute, end_hour * 60 + end_minute

    @staticmethod
    def _is_within_window(minutes: int, start_minutes: int, end_minutes: int) -> bool:
        """Return True when minutes falls within a window, handling windows crossing midnight."""
        if start_minutes == end_minutes:
            return False
        if start_minutes < end_minutes:
            return start_minutes <= minutes < end_minutes
        return minutes >= start_minutes or minutes < end_minutes

    @staticmethod
    def _parse_datetime(value: str) -> datetime | None:
        """Parse a date-time string into a datetime object, or None for unrecognised formats."""
        normalized = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(normalized)
        except ValueError:
            pass
        try:
            return datetime.strptime(normalized, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                return datetime.strptime(normalized, "%Y-%m-%d %H:%M")
            except ValueError:
                return None
