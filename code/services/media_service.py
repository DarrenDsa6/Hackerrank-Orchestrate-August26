"""Media resolution service that maps media IDs to validated on-disk file paths."""

from __future__ import annotations

import os

import pandas as pd

from config.settings import Config
from utils.decorators import with_retry
from utils.exceptions import DataLoadError
from utils.logger import get_logger


class MediaService:
    """Loads media metadata tables and resolves media IDs to absolute file paths.

    Metadata is loaded lazily via :meth:`load_metadata` so callers can guard
    loading failures (for example at startup) with clean, meaningful messages.
    """

    def __init__(self, config: Config) -> None:
        """Store the config and set up the logger; metadata is loaded on demand."""
        self._config = config
        self._logger = get_logger(__name__)
        self._images: pd.DataFrame | None = None
        self._voice_notes: pd.DataFrame | None = None

    @with_retry(max_retries=3, delay_seconds=2)
    def _read_csv_safe(self, filepath: str) -> pd.DataFrame:
        """Read a CSV file into a DataFrame, delegating transient-error retries to the decorator."""
        return pd.read_csv(filepath)

    def load_metadata(self) -> None:
        """Load both media metadata tables, raising DataLoadError if any file is unreadable."""
        self._images = self._load_metadata_table("images.csv")
        self._voice_notes = self._load_metadata_table("voice_notes.csv")

    def _load_metadata_table(self, filename: str) -> pd.DataFrame:
        """Read one media metadata CSV, wrapping terminal failures in DataLoadError."""
        filepath = self._config.dataset_dir / filename
        try:
            return self._read_csv_safe(str(filepath))
        except Exception as exc:
            raise DataLoadError(
                f"Failed to load media metadata '{filename}' (expected at {filepath}): {exc}"
            ) from exc

    def get_media_path(self, media_type: str, media_id: str) -> str | None:
        """Return the absolute path to a media file, or None if it cannot be found on disk."""
        if media_type == "image":
            metadata, id_column, subdir = self._require_loaded(
                self._images, "images"
            ), "image_id", "images"
        elif media_type == "voice":
            metadata, id_column, subdir = self._require_loaded(
                self._voice_notes, "voice_notes"
            ), "voice_note_id", "audio"
        else:
            self._logger.warning("Unsupported media_type '%s' for media_id '%s'.", media_type, media_id)
            return None

        matches = metadata.loc[metadata[id_column] == media_id]
        if matches.empty:
            self._logger.warning("No metadata row found for %s '%s'.", media_type, media_id)
            return None

        raw_file_path = matches.iloc[0]["file_path"]
        if not isinstance(raw_file_path, str) or not raw_file_path.strip():
            self._logger.warning("Empty file_path for %s '%s'.", media_type, media_id)
            return None

        absolute_path = os.path.abspath(
            os.path.join(str(self._config.media_dir), subdir, os.path.basename(raw_file_path))
        )
        if os.path.exists(absolute_path):
            return absolute_path

        self._logger.warning("Media file not found on disk: %s", absolute_path)
        return None

    @staticmethod
    def _require_loaded(dataframe: pd.DataFrame | None, dataset_name: str) -> pd.DataFrame:
        """Return the loaded metadata table, raising DataLoadError if load_metadata was never called."""
        if dataframe is None:
            raise DataLoadError(
                f"Media metadata '{dataset_name}' is not loaded; call load_metadata() first."
            )
        return dataframe
