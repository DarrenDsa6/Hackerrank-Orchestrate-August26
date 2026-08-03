"""OpenRouter provider adapter via the OpenAI-compatible chat completions API."""

from __future__ import annotations

from typing import Final

from openai import OpenAI

from services.providers.base import ProviderAdapter, parse_routing_decision
from utils.media_encoder import build_media_content_parts

OPENROUTER_TEXT_MODELS: Final[tuple[str, ...]] = (
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
)

OPENROUTER_IMAGE_MODELS: Final[tuple[str, ...]] = (
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "google/gemma-4-31b-it:free",
)


class OpenRouterProvider(ProviderAdapter):
    """Routes decisions through OpenRouter models, rotating across every OpenRouter API key.

    Attaches image/audio content parts when a media file is present so multimodal messages
    can be routed through OpenRouter before falling back to Gemini.
    """

    name = "openrouter"

    BASE_URL: Final[str] = "https://openrouter.ai/api/v1"

    def __init__(
        self,
        api_keys: list[str],
        model_ids: list[str] | None = None,
        logger=None,
        escalate_on_any_error: bool = False,
    ) -> None:
        super().__init__(
            api_keys,
            model_ids or list(OPENROUTER_TEXT_MODELS),
            logger,
            escalate_on_any_error,
        )

    def generate(
        self,
        model_id: str,
        api_key: str,
        prompt_text: str,
        media_path: str | None,
        message_id: str,
    ):
        client = OpenAI(api_key=api_key, base_url=self.BASE_URL)
        content = self._build_content(prompt_text, media_path)
        response = client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": content}],
            response_format={"type": "json_object"},
            temperature=0.1,
            max_tokens=512,
        )
        text = response.choices[0].message.content
        if not text:
            raise ValueError(f"Empty response content from OpenRouter model '{model_id}'.")
        return parse_routing_decision(text, message_id, self._logger)

    def _build_content(self, prompt_text: str, media_path: str | None) -> str | list[dict]:
        """Return a text-only prompt or a content-part list that includes the media file."""
        media_parts = build_media_content_parts(media_path)
        if not media_parts:
            return prompt_text
        self._logger.info("Attaching media parts to OpenRouter request for multimodal reasoning.")
        return [{"type": "text", "text": prompt_text}] + media_parts
