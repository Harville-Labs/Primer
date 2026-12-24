"""Alembic environment for the Chat schema; see primer_service.migrations."""

from __future__ import annotations

from primer_service.migrations import run_migrations

from primer_chat.models import CHAT_SCHEMA, Base

run_migrations(CHAT_SCHEMA, Base.metadata)
