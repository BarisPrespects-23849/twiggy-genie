"""Genie conversations (Phase 4D): the conversation, its turns (one user message and Genie's reply each),
the events each turn streamed, and the chat restrictions a user has stated across conversations.

What is stored where:
- `conversations.state`: the agent state needed to continue after a restart (phase, options shown,
  dishes the user named or picked, restrictions, limits, pending question). No secrets.
- `conversations.secrets`: the pending preview's confirmation id and any approval tokens. Kept apart so
  no API, event or transcript ever reads it. These are useless without the user's MCP credential (only
  the SHA-256 of which is stored), single use and short lived, and they are dropped when consumed.
- `conversation_events`: the redacted, versioned events exactly as they were streamed. Replays on
  reconnect come from here.
- No raw bearer token is stored anywhere: Genie's per-turn MCP credential lives in memory for one turn.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.constants import DIETS
from app.models.base import Base, created_at_column, sql_in

TURN_STATUSES: tuple[str, ...] = ("running", "completed", "failed", "interrupted")
MAX_MESSAGE_CHARS = 1000


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String(80), nullable=False, server_default="New chat")
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    secrets: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    phase: Mapped[str] = mapped_column(String(24), nullable=False, server_default="idle")
    awaiting_reply_to: Mapped[str | None] = mapped_column(String(32))
    next_seq: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")  # last seq assigned
    turn_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_turn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("next_seq >= 0 AND turn_count >= 0", name="counters_non_negative"),
        Index("ix_conversations_user_updated", "user_id", "updated_at"),
    )


class ConversationTurn(Base):
    """One user message and Genie's reply. `status` is the turn's lifecycle; at most one turn per user runs
    at a time (a partial unique index), so two tabs can never drive the shared cart concurrently."""

    __tablename__ = "conversation_turns"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    client_message_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_text: Mapped[str] = mapped_column(Text, nullable=False)
    in_reply_to: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="running")
    assistant_text: Mapped[str | None] = mapped_column(Text)
    prompt_id: Mapped[str | None] = mapped_column(String(32))
    phase: Mapped[str | None] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime] = created_at_column()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("conversation_id", "client_message_id", name="uq_conversation_turns_client_message"),
        UniqueConstraint("conversation_id", "number", name="uq_conversation_turns_number"),
        CheckConstraint(f"status IN {sql_in(TURN_STATUSES)}", name="status_valid"),
        CheckConstraint(f"char_length(user_text) <= {MAX_MESSAGE_CHARS}", name="user_text_length"),
        Index(
            "uq_conversation_turns_one_running_per_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )


class ConversationEvent(Base):
    """A redacted, versioned event as it was streamed. `seq` orders events within a conversation and is the
    SSE id the browser sends back (Last-Event-ID) to resume."""

    __tablename__ = "conversation_events"
    __mapper_args__ = {"eager_defaults": True}  # created_at comes back in the INSERT's RETURNING

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_turns.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created_at_column()

    __table_args__ = (
        UniqueConstraint("conversation_id", "seq", name="uq_conversation_events_seq"),
        CheckConstraint("seq > 0", name="seq_positive"),
        Index("ix_conversation_events_turn_id", "turn_id"),
    )


class ChatRestriction(Base):
    """Allergens and a stricter diet the user stated in any Genie conversation. They apply to every Genie
    conversation of this user and only tighten; the signed-in user can clear them explicitly. The profile
    is never changed by chat."""

    __tablename__ = "chat_restrictions"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    diet: Mapped[str | None] = mapped_column(String(12))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("cardinality(allergens) <= 40", name="allergens_limit"),
        CheckConstraint(f"diet IS NULL OR diet IN {sql_in(DIETS)}", name="diet_valid"),
    )
