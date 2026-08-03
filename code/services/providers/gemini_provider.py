"""Gemini provider adapter using the native google-generativeai SDK."""

from __future__ import annotations

from typing import Any

import google.generativeai as genai

from models.schemas import RoutingDecision
from services.providers.base import ProviderAdapter, parse_routing_decision


class GeminiProvider(ProviderAdapter):
    """Routes decisions through the active Gemini model chain, rotating across every Gemini key."""

    name = "gemini"

    def __init__(
        self,
        api_keys: list[str],
        model_ids: list[str],
        logger=None,
    ) -> None:
        super().__init__(api_keys, model_ids, logger)
        self._media_cache: dict[str, Any] = {}

    def generate(
        self,
        model_id: str,
        api_key: str,
        prompt_text: str,
        media_path: str | None,
        message_id: str,
    ):
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel(model_name=model_id)
        generation_config = genai.types.GenerationConfig(
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=RoutingDecision,
        )
        contents = self._build_contents(prompt_text, media_path)
        response = model.generate_content(contents, generation_config=generation_config)
        if not response.text:
            raise ValueError(f"Empty response content from Gemini model '{model_id}'.")
        return parse_routing_decision(response.text, message_id, self._logger)

    def _build_contents(self, prompt_text: str, media_path: str | None) -> list | str:
        """Return the Gemini contents, attaching a cached uploaded media file when present."""
        if not media_path:
            return prompt_text
        media_file = self._media_cache.get(media_path)
        if media_file is None:
            self._logger.info("Uploading media for LLM reasoning: %s", media_path)
            media_file = genai.upload_file(media_path)
            self._media_cache[media_path] = media_file
        return [media_file, prompt_text]
