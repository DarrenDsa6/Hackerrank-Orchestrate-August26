"""Orchestration entry point for the Message Notification Router."""

import sys
from pathlib import Path

from pydantic import ValidationError

PROJECT_ROOT: Path = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Config
from core.context_builder import ContextBuilder
from core.guardrails import GuardrailService
from core.orchestrator import Orchestrator
from services.data_service import DataService
from services.llm_service import LLMService
from services.media_service import MediaService
from utils.exceptions import DataLoadError
from utils.exporter import export_predictions_to_csv
from utils.logger import get_logger, setup_logging


def main() -> None:
    """Initialize all services, route every incoming message, and write the submission output CSV."""
    setup_logging()
    logger = get_logger("message_router.main")

    try:
        config = Config()
    except ValidationError as exc:
        logger.error("Configuration validation failed: %s", exc)
        raise SystemExit(1) from exc

    logger.info("Configuration loaded successfully. Dataset: %s", config.dataset_dir)
    logger.info("Input messages: %s", config.messages_csv_path)
    logger.info("Submission output: %s", config.output_csv_path)

    data_service = DataService(config=config)
    try:
        data_service.load_datasets()
    except DataLoadError as exc:
        logger.error("Dataset loading failed: %s", exc)
        raise SystemExit(1) from exc

    media_service = MediaService(config=config)
    try:
        media_service.load_metadata()
    except DataLoadError as exc:
        logger.error("Media metadata loading failed: %s", exc)
        raise SystemExit(1) from exc

    try:
        data_service.get_all_incoming_messages()
    except DataLoadError as exc:
        logger.error("Incoming messages loading failed: %s", exc)
        raise SystemExit(1) from exc

    context_builder = ContextBuilder(data_service=data_service, media_service=media_service)
    guardrail_service = GuardrailService()
    llm_service = LLMService(config=config)
    orchestrator = Orchestrator(
        data_service=data_service,
        guardrail_service=guardrail_service,
        context_builder=context_builder,
        llm_service=llm_service,
    )

    logger.info("Routing all incoming messages...")
    decisions = orchestrator.process_all_messages()

    expected_message_ids = [
        message.message_id for message in data_service.get_all_incoming_messages()
    ]
    export_predictions_to_csv(
        decisions,
        filepath=str(config.output_csv_path),
        expected_message_ids=expected_message_ids,
    )
    logger.info(
        "Wrote %d predictions to %s",
        len(decisions),
        config.output_csv_path,
    )


if __name__ == "__main__":
    main()
