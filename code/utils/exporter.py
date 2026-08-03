"""CSV export utilities for routing predictions."""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Final

from models.schemas import RoutingDecision
from utils.logger import get_logger

_OUTPUT_COLUMNS: Final[list[str]] = [
    "message_id",
    "action",
    "message_type",
    "reason",
    "confidence",
    "evidence_message_ids",
]


def export_predictions_to_csv(
    decisions: list[RoutingDecision],
    filepath: str = "output.csv",
    expected_message_ids: list[str] | None = None,
) -> None:
    """Write routing decisions to CSV with strictly ordered columns, warning on coverage gaps."""
    logger = get_logger(__name__)
    if expected_message_ids is not None:
        _log_coverage_issues(decisions, expected_message_ids, logger)

    output_path = Path(filepath)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_OUTPUT_COLUMNS)
        writer.writeheader()
        for decision in decisions:
            writer.writerow(_to_output_row(decision))


def _to_output_row(decision: RoutingDecision) -> dict:
    """Convert a RoutingDecision into a flat CSV row with enums rendered as raw strings."""
    return {
        "message_id": decision.message_id,
        "action": decision.action.value,
        "message_type": decision.message_type.value,
        "reason": decision.reason,
        "confidence": decision.confidence,
        "evidence_message_ids": decision.evidence_message_ids,
    }


def _log_coverage_issues(
    decisions: list[RoutingDecision],
    expected_message_ids: list[str],
    logger,
) -> None:
    """Log warnings for any expected message IDs that are missing or duplicated."""
    id_counts = Counter(decision.message_id for decision in decisions)
    missing = [message_id for message_id in expected_message_ids if id_counts[message_id] == 0]
    duplicated = [message_id for message_id, count in id_counts.items() if count > 1]
    if missing:
        logger.warning(
            "Missing predictions for %d message(s): %s",
            len(missing),
            missing[:10],
        )
    if duplicated:
        logger.warning("Duplicate predictions for message(s): %s", duplicated[:10])
