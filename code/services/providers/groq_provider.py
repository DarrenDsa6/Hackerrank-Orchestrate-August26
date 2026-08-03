"""Groq provider adapter using the Groq Python SDK."""

from __future__ import annotations

from typing import Final

from groq import Groq

from services.providers.base import ProviderAdapter, parse_routing_decision

DEFAULT_GROQ_MODELS: Final[tuple[str, ...]] = ("llama-3.3-70b-versatile", "gpt-oss-20b")


class GroqProvider(ProviderAdapter):
    """Routes decisions through Groq-hosted chat models, rotating across every Groq API key."""

    name = "groq"

    def __init__(
        self,
        api_keys: list[str],
        model_ids: list[str] | None = None,
        logger=None,
    ) -> None:
        super().__init__(api_keys, model_ids or list(DEFAULT_GROQ_MODELS), logger)

    def generate(
        self,
        model_id: str,
        api_key: str,
        prompt_text: str,
        media_path: str | None,
        message_id: str,
    ):
        client = Groq(api_key=api_key)
        response = client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": prompt_text}],
            response_format={"type": "json_object"},
            temperature=0.1,
        )
        text = response.choices[0].message.content
        if not text:
            raise ValueError(f"Empty response content from Groq model '{model_id}'.")
        return parse_routing_decision(text, message_id, self._logger)
