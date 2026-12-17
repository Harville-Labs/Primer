"""Programmatic access to this service's migrations, for tests and entrypoints."""

from pathlib import Path

from primer_service.migrations import Migrations

_migrations = Migrations(Path(__file__).resolve().parent / "alembic")
upgrade_to_head = _migrations.upgrade_to_head
downgrade_to_base = _migrations.downgrade_to_base
check_for_drift = _migrations.check_for_drift
