"""Pydantic data schemas and enums for the Message Notification Router."""

from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

ConversationType = Literal["personal", "group", "business"]
MediaType = Literal["", "image", "voice"]


class ActionEnum(str, Enum):
    """Final routing decision for an incoming message."""

    NOTIFY = "notify"
    DIGEST = "digest"
    MUTE = "mute"


class MessageTypeEnum(str, Enum):
    """Best-fit message category assigned by the router."""

    PERSONAL = "personal"
    URGENT = "urgent"
    EVENT = "event"
    PAYMENT = "payment"
    BUSINESS_UPDATE = "business_update"
    PROMOTION = "promotion"
    GREETING = "greeting"
    FORWARD = "forward"
    SPAM = "spam"
    SCAM = "scam"
    UNKNOWN = "unknown"


class IncomingMessage(BaseModel):
    """Schema for a single incoming message row in dataset/messages.csv."""

    message_id: str
    user_id: str
    conversation_type: ConversationType
    group_id: Optional[str] = None
    business_id: Optional[str] = None
    sender_user_id: Optional[str] = None
    created_at: str
    message_text: str = ""
    media_type: MediaType = ""
    media_id: Optional[str] = None
    forwarded_count: int = Field(default=0, ge=0)


class RoutingDecision(BaseModel):
    """Strict output schema for one prediction row in dataset/output.csv."""

    message_id: str
    action: ActionEnum
    message_type: MessageTypeEnum
    reason: str
    confidence: float
    evidence_message_ids: str

    @field_validator("confidence")
    @classmethod
    def confidence_must_be_in_range(cls, value: float) -> float:
        """Reject confidence values that fall outside the 0..1 range."""
        if not 0.0 <= value <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        return value
