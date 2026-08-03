"""Application configuration for the Message Notification Router."""

from pathlib import Path
from typing import Annotated, Any, Final

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_DIR: Final[Path] = PROJECT_ROOT / "dataset"
DEFAULT_GEMINI_MODEL: Final[str] = "gemini-2.5-flash-lite"


class Config(BaseSettings):
    """Strictly validated application settings sourced from the environment and the .env file."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    groq_keys: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias="GROQ_API_KEYS",
    )
    openrouter_keys: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias="OPENROUTER_API_KEYS",
    )
    gemini_keys: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias="GEMINI_API_KEYS",
    )

    groq_key: str = Field(default="", validation_alias="GROQ_API_KEY")
    openrouter_key: str = Field(default="", validation_alias="OPENROUTER_API_KEY")
    gemini_key: str = Field(default="", validation_alias="GEMINI_API_KEY")

    gemini_model_chain: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [DEFAULT_GEMINI_MODEL],
        validation_alias="GEMINI_MODEL_CHAIN",
    )
    dataset_dir: Path = DEFAULT_DATASET_DIR

    @field_validator("groq_keys", "openrouter_keys", "gemini_keys", mode="before")
    @classmethod
    def split_key_pool(cls, value: Any) -> list[str]:
        """Parse a comma-separated key pool string from the environment into a list of keys."""
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [part.strip() for part in str(value).split(",") if part.strip()]

    @field_validator("gemini_model_chain", mode="before")
    @classmethod
    def split_model_chain(cls, value: Any) -> list[str]:
        """Parse a comma-separated GEMINI_MODEL_CHAIN string into a list of model ids."""
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [part.strip() for part in str(value).split(",") if part.strip()]

    @field_validator("groq_keys", "openrouter_keys", "gemini_keys")
    @classmethod
    def key_pool_must_not_contain_blanks(cls, value: list[str]) -> list[str]:
        """Drop blank entries from each key pool."""
        return [key.strip() for key in value if key and key.strip()]

    @field_validator("gemini_model_chain")
    @classmethod
    def gemini_model_chain_must_not_be_empty(cls, value: list[str]) -> list[str]:
        """Fail fast when no active Gemini models are configured for the fallback chain."""
        cleaned = [model.strip() for model in value if model.strip()]
        if not cleaned:
            raise ValueError("gemini_model_chain must contain at least one active Gemini model.")
        return cleaned

    @model_validator(mode="after")
    def merge_legacy_singular_keys(self) -> "Config":
        """Fold legacy singular key variables into their pools when no pool value already has them.

        Keeps backward compatibility with GROQ_API_KEY / OPENROUTER_API_KEY / GEMINI_API_KEY
        while giving comma-separated pools precedence.
        """
        for pool_attr, legacy_attr in (
            ("groq_keys", "groq_key"),
            ("openrouter_keys", "openrouter_key"),
            ("gemini_keys", "gemini_key"),
        ):
            pool = getattr(self, pool_attr)
            legacy = getattr(self, legacy_attr).strip()
            if legacy and legacy not in pool:
                pool.append(legacy)
            setattr(self, pool_attr, pool)
        return self

    @model_validator(mode="after")
    def at_least_one_key_pool_must_be_configured(self) -> "Config":
        """Fail fast when no provider API key pool is configured in the environment."""
        if not (self.groq_keys or self.openrouter_keys or self.gemini_keys):
            raise ValueError(
                "At least one API key pool must be set in the .env file: "
                "GROQ_API_KEYS, OPENROUTER_API_KEYS, or GEMINI_API_KEYS."
            )
        return self

    @model_validator(mode="after")
    def validate_dataset_paths(self) -> "Config":
        """Fail fast when required dataset files are missing so errors surface early."""
        if not self.dataset_dir.is_dir():
            raise ValueError(f"Dataset directory does not exist: {self.dataset_dir}")
        if not self.messages_csv_path.is_file():
            raise ValueError(f"Messages CSV does not exist: {self.messages_csv_path}")
        return self

    @property
    def messages_csv_path(self) -> Path:
        """Return the absolute path to the incoming messages CSV."""
        return self.dataset_dir / "messages.csv"

    @property
    def output_csv_path(self) -> Path:
        """Return the absolute path to the submission output CSV."""
        return self.dataset_dir / "output.csv"

    @property
    def media_dir(self) -> Path:
        """Return the absolute path to the directory containing media assets."""
        return self.dataset_dir / "media"
