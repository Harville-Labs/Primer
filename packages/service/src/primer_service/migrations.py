"""The Alembic environment every service that owns a schema runs.

Control, Chat and Lab each had a copy of this, identical but for the schema
name. Each service's `env.py` now names its schema and metadata and calls
`run_migrations`.

Migrations run as the database's owner. A service at runtime need not: when
the deployment names a runtime role, the migration run creates it and grants
it the rows of this one schema and nothing else, so a compromised Chat can
read conversations but not Control's libraries, and no service can alter a
table. The grants are made again on every run rather than through default
privileges, because a run is what adds tables and it is then already there to
grant them.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic import command, context
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Connection, MetaData, engine_from_config, pool, text

from primer_service.db import as_sync_url
from primer_service.settings import (
    RuntimeRole,
    database_url_from_env,
    runtime_role_from_env,
)


def grant_runtime_role(connection: Connection, schema: str, role: RuntimeRole) -> None:
    """Create `role` if it is missing, and give it the rows of `schema` alone.

    The password is set on every run, so rotating it is a matter of changing
    the Secret and upgrading. Quoted by psycopg rather than formatted in,
    since a password may hold anything a statement would need escaped.
    """
    ident = sql.Identifier(role.name)
    target = sql.Identifier(schema)
    exists = connection.execute(
        text("SELECT 1 FROM pg_roles WHERE rolname = :name"), {"name": role.name}
    ).scalar()
    verb = sql.SQL("ALTER ROLE") if exists else sql.SQL("CREATE ROLE")
    database = connection.execute(text("SELECT current_database()")).scalar_one()
    statements = [
        sql.SQL("{} {} WITH LOGIN PASSWORD {}").format(verb, ident, sql.Literal(role.password)),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), ident),
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(target, ident),
        sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {} TO {}").format(
            target, ident
        ),
        sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}").format(target, ident),
        sql.SQL("REVOKE INSERT, UPDATE, DELETE ON {}.alembic_version FROM {}").format(
            target, ident
        ),
    ]
    raw = connection.connection.driver_connection
    if raw is None:
        raise RuntimeError("The migration connection was closed before its role could be granted")
    with raw.cursor() as cursor:
        for statement in statements:
            cursor.execute(statement)


def _database_url() -> str:
    """Where migrations run: from the caller, never from a file in the repository.

    A service's `migrations` module sets the URL directly; the alembic CLI,
    which is what the chart and Compose run, reads PRIMER_DATABASE_URL.
    """
    configured = context.config.get_main_option("sqlalchemy.url", None)
    if configured:
        return configured
    return as_sync_url(database_url_from_env())


def run_migrations(schema: str, metadata: MetaData) -> None:
    """Migrate `schema`, and only it, then grant the runtime role if one is named.

    Synchronous: migrations are a one-shot operational step, so the async
    driver the application uses buys nothing here and complicates failure
    modes. The schemas share a database but not a migration history, so
    autogenerate ignores every other service's tables.
    """
    url = _database_url()
    config = context.config
    config.set_main_option("sqlalchemy.url", url)

    def include_object(obj, name, type_, reflected, compare_to) -> bool:
        if type_ == "table":
            return obj.schema == schema
        return True

    if context.is_offline_mode():
        context.configure(
            url=url,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            target_metadata=metadata,
            include_schemas=True,
            include_object=include_object,
            version_table_schema=schema,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    role = runtime_role_from_env()
    section = dict(config.get_section(config.config_ini_section, {}))
    section["sqlalchemy.url"] = url
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        connection.commit()
        context.configure(
            connection=connection,
            target_metadata=metadata,
            include_schemas=True,
            include_object=include_object,
            version_table_schema=schema,
        )
        with context.begin_transaction():
            context.run_migrations()
        if role is not None:
            grant_runtime_role(connection, schema, role)
            connection.commit()


@dataclass(frozen=True)
class Migrations:
    """One service's Alembic scripts, run from tests and entrypoints."""

    script_location: Path

    def config(self, url: str) -> Config:
        config = Config()
        config.set_main_option("script_location", str(self.script_location))
        config.set_main_option("sqlalchemy.url", as_sync_url(url))
        return config

    def upgrade_to_head(self, url: str) -> None:
        command.upgrade(self.config(url), "head")

    def downgrade_to_base(self, url: str) -> None:
        command.downgrade(self.config(url), "base")

    def check_for_drift(self, url: str) -> None:
        """Raise if the models describe a schema the migrations do not produce."""
        command.check(self.config(url))
