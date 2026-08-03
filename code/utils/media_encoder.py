"""Helpers for encoding local media files into OpenAI-compatible multimodal content parts."""

from __future__ import annotations

import base64
from pathlib import Path

_IMAGE_MIME_BY_EXTENSION: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_AUDIO_FORMAT_BY_EXTENSION: dict[str, str] = {
    ".wav": "wav",
    ".mp3": "mp3",
    ".m4a": "aac",
    ".aac": "aac",
    ".opus": "opus",
    ".ogg": "opus",
    ".webm": "opus",
}


def build_media_content_parts(media_path: str | None) -> list[dict]:
    """Return OpenAI-compatible multimodal content parts for a media file, or an empty list.

    Images become data-URL ``image_url`` parts and audio becomes ``input_audio`` parts.
    Missing, unsupported, or unreadable files yield no parts so callers can degrade to a
    text-only prompt instead of failing the whole request.
    """
    if not media_path:
        return []
    path = Path(media_path)
    extension = path.suffix.lower()
    if extension in _IMAGE_MIME_BY_EXTENSION:
        return _build_image_part(path, _IMAGE_MIME_BY_EXTENSION[extension])
    if extension in _AUDIO_FORMAT_BY_EXTENSION:
        return _build_audio_part(path, _AUDIO_FORMAT_BY_EXTENSION[extension])
    return []


def _build_image_part(path: Path, mime: str) -> list[dict]:
    encoded = _encode_file(path)
    if encoded is None:
        return []
    return [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}]


def _build_audio_part(path: Path, audio_format: str) -> list[dict]:
    encoded = _encode_file(path)
    if encoded is None:
        return []
    return [{"type": "input_audio", "input_audio": {"data": encoded, "format": audio_format}}]


def _encode_file(path: Path) -> str | None:
    try:
        return base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError:
        return None
