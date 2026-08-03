"""Batch orchestration that runs every message through guardrails and the LLM router."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Final

from core.context_builder import ContextBuilder
from core.guardrails import GuardrailService
from models.schemas import IncomingMessage, RoutingDecision
from services.data_service import DataService
from utils.logger import get_logger

if TYPE_CHECKING:
    from services.llm_service import LLMService

_PROGRESS_LOG_INTERVAL: Final[int] = 10
_LLM_THROTTLE_SECONDS: Final[float] = 20.0


class Orchestrator:
    """Coordinates data, guardrails, context engineering, and LLM routing for all messages."""

    def __init__(
        self,
        data_service: DataService,
        guardrail_service: GuardrailService,
        context_builder: ContextBuilder,
        llm_service: LLMService,
    ) -> None:
        """Store the services required to run the full routing pipeline."""
        self._data_service = data_service
        self._guardrail_service = guardrail_service
        self._context_builder = context_builder
        self._llm_service = llm_service
        self._logger = get_logger(__name__)

    def process_all_messages(self) -> list[RoutingDecision]:
        """Route every incoming message through guardrails and the LLM, returning all decisions."""
        messages = self._data_service.get_all_incoming_messages()
        decisions: list[RoutingDecision] = []
        total = len(messages)
        for index, message in enumerate(messages, start=1):
            if index % _PROGRESS_LOG_INTERVAL == 0 or index == total:
                self._logger.info("Processing %d/%d...", index, total)
            decisions.append(self._process_single_message(message))
        return decisions

    def _process_single_message(self, message: IncomingMessage) -> RoutingDecision:
        """Return the routing decision for one message, applying guardrails before the LLM."""
        guardrail_decision = self._apply_guardrails(message)
        if guardrail_decision is not None:
            return guardrail_decision
        deterministic_decision = self._guardrail_service.check_deterministic_intent(message)
        if deterministic_decision is not None:
            return deterministic_decision
        context_payload = self._context_builder.build_message_context(message)
        constraint = self._guardrail_service.check_notification_fatigue(
            self._fetch_daily_summary_context(message)
        )
        self._throttle_before_llm_call()
        decision = self._llm_service.route_message(context_payload, constraint)
        return decision

    def _throttle_before_llm_call(self) -> None:
        """Sleep before every LLM request so the batch stays below the API rate ceiling."""
        self._logger.info(
            "Rate limit throttle: sleeping %.1f seconds before the LLM call...",
            _LLM_THROTTLE_SECONDS,
        )
        time.sleep(_LLM_THROTTLE_SECONDS)

    def _apply_guardrails(self, message: IncomingMessage) -> RoutingDecision | None:
        """Return a guardrail decision when a deterministic rule fires, or None to proceed."""
        business_context = (
            self._data_service.get_business_context(message.business_id)
            if message.business_id
            else None
        )
        group_member_context = (
            self._data_service.get_user_group_relationship(message.user_id, message.group_id)
            if message.group_id
            else None
        )
        decision = self._guardrail_service.check_business_scam(message, business_context)
        if decision is not None:
            return decision
        decision = self._guardrail_service.check_explicit_group_mute(message, group_member_context)
        if decision is not None:
            return decision
        return None

    def _fetch_daily_summary_context(self, message: IncomingMessage) -> dict | None:
        """Return the daily notification summary context for the message's user and date."""
        message_date = message.created_at[:10] if message.created_at else None
        return self._data_service.get_daily_summary_context(message.user_id, message_date)
