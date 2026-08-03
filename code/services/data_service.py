"""Data ingestion service that loads static CSV datasets with retry resiliency."""

from __future__ import annotations

from typing import Any

import pandas as pd

from config.settings import Config
from models.schemas import IncomingMessage
from utils.decorators import with_retry
from utils.exceptions import DataLoadError


class DataService:
    """Loads static CSV datasets into memory and exposes typed row-level context lookups."""

    def __init__(self, config: Config) -> None:
        """Store the application config and initialise empty holders for every dataset."""
        self._config = config
        self._users: pd.DataFrame | None = None
        self._groups: pd.DataFrame | None = None
        self._group_members: pd.DataFrame | None = None
        self._business_accounts: pd.DataFrame | None = None
        self._message_events: pd.DataFrame | None = None
        self._daily_notification_summary: pd.DataFrame | None = None
        self._incoming_messages: list[IncomingMessage] | None = None

    @with_retry(max_retries=3, delay_seconds=2)
    def _read_csv_safe(self, filepath: str) -> pd.DataFrame:
        """Read a CSV file into a DataFrame, delegating transient-error retries to the decorator."""
        return pd.read_csv(filepath)

    def load_datasets(self) -> None:
        """Load all static datasets into memory, raising DataLoadError if any file cannot be read."""
        dataset_dir = self._config.dataset_dir
        try:
            self._users = self._read_csv_safe(str(dataset_dir / "users.csv"))
            self._groups = self._read_csv_safe(str(dataset_dir / "groups.csv"))
            self._group_members = self._read_csv_safe(str(dataset_dir / "group_members.csv"))
            self._business_accounts = self._read_csv_safe(str(dataset_dir / "business_accounts.csv"))
            self._message_events = self._read_csv_safe(str(dataset_dir / "message_events.csv"))
            self._daily_notification_summary = self._read_csv_safe(
                str(dataset_dir / "daily_notification_summary.csv")
            )
        except Exception as exc:
            raise DataLoadError(f"Failed to load dataset files: {exc}") from exc

    def get_user_context(self, user_id: str) -> dict | None:
        """Return the user row as a dict, or None if the user_id does not exist."""
        users = self._require_loaded(self._users, "users")
        matches = users.loc[users["user_id"] == user_id]
        return self._row_to_dict(matches.iloc[0]) if not matches.empty else None

    def get_group_context(self, group_id: str) -> dict | None:
        """Return the group row as a dict, or None if the group_id does not exist."""
        groups = self._require_loaded(self._groups, "groups")
        matches = groups.loc[groups["group_id"] == group_id]
        return self._row_to_dict(matches.iloc[0]) if not matches.empty else None

    def get_user_group_relationship(self, user_id: str, group_id: str) -> dict | None:
        """Return the group-membership row for a user/group pair, or None if it does not exist."""
        group_members = self._require_loaded(self._group_members, "group_members")
        matches = group_members.loc[
            (group_members["user_id"] == user_id) & (group_members["group_id"] == group_id)
        ]
        return self._row_to_dict(matches.iloc[0]) if not matches.empty else None

    def get_business_context(self, business_id: str) -> dict | None:
        """Return the business-account row as a dict, or None if the business_id does not exist."""
        business_accounts = self._require_loaded(self._business_accounts, "business_accounts")
        matches = business_accounts.loc[business_accounts["business_id"] == business_id]
        return self._row_to_dict(matches.iloc[0]) if not matches.empty else None

    def get_user_engagement_summary(self, user_id: str) -> dict:
        """Return aggregate open/reply/dismiss rates for a user from message_events.csv."""
        events = self._require_loaded(self._message_events, "message_events")
        user_events = events.loc[events["user_id"] == user_id]
        total = len(user_events)
        if total == 0:
            return {
                "events_count": 0,
                "opened_rate": 0.0,
                "replied_rate": 0.0,
                "dismissed_rate": 0.0,
                "reported_count": 0,
            }
        return {
            "events_count": total,
            "opened_rate": round(float(user_events["message_opened"].sum()) / total, 3),
            "replied_rate": round(float(user_events["message_replied"].sum()) / total, 3),
            "dismissed_rate": round(float(user_events["notification_dismissed"].sum()) / total, 3),
            "reported_count": int(user_events["message_reported"].sum()),
        }

    def get_daily_summary_context(
        self,
        user_id: str,
        message_date: str | None = None,
    ) -> dict | None:
        """Return the daily notification summary row for a user, preferring the given date."""
        summaries = self._require_loaded(
            self._daily_notification_summary, "daily_notification_summary"
        )
        user_summaries = summaries.loc[summaries["user_id"] == user_id]
        if user_summaries.empty:
            return None
        if message_date:
            dated = user_summaries.loc[user_summaries["date"].astype(str) == message_date]
            if not dated.empty:
                return self._row_to_dict(dated.iloc[0])
        most_recent = user_summaries.sort_values("date", ascending=False).iloc[0]
        return self._row_to_dict(most_recent)

    def get_all_incoming_messages(self) -> list[IncomingMessage]:
        """Return all incoming messages as typed models, loading them on first access."""
        if self._incoming_messages is None:
            self._incoming_messages = self._load_incoming_messages()
        return self._incoming_messages

    @staticmethod
    def _row_to_incoming_message(record: dict) -> IncomingMessage:
        """Convert a raw CSV record into a validated IncomingMessage model."""
        cleaned = {key: (None if pd.isna(value) else value) for key, value in record.items()}
        if cleaned.get("media_type") is None:
            cleaned["media_type"] = ""
        if cleaned.get("message_text") is None:
            cleaned["message_text"] = ""
        if cleaned.get("forwarded_count") is None:
            cleaned["forwarded_count"] = 0
        return IncomingMessage.model_validate(cleaned)

    def _load_incoming_messages(self) -> list[IncomingMessage]:
        """Load dataset/messages.csv into typed IncomingMessage models."""
        messages_csv = self._config.dataset_dir / "messages.csv"
        try:
            rows = self._read_csv_safe(str(messages_csv))
        except Exception as exc:
            raise DataLoadError(
                f"Failed to load incoming messages CSV '{messages_csv}': {exc}"
            ) from exc
        return [
            self._row_to_incoming_message(record)
            for record in rows.to_dict(orient="records")
        ]

    @staticmethod
    def _row_to_dict(row: pd.Series) -> dict[str, Any]:
        """Convert a pandas row to a plain dict, normalising NaN values to None."""
        return {column: (None if pd.isna(value) else value) for column, value in row.items()}

    @staticmethod
    def _require_loaded(dataframe: pd.DataFrame | None, dataset_name: str) -> pd.DataFrame:
        """Return the loaded dataset, raising DataLoadError if load_datasets was never called."""
        if dataframe is None:
            raise DataLoadError(
                f"Dataset '{dataset_name}' is not loaded; call load_datasets() first."
            )
        return dataframe
