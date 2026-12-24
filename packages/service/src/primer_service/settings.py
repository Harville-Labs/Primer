"""What a migration run reads from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass

DATABASE_URL_ENV = "PRIMER_DATABASE_URL"
RUNTIME_ROLE_ENV = "PRIMER_DATABASE_RUNTIME_ROLE"
RUNTIME_PASSWORD_ENV = "PRIMER_DATABASE_RUNTIME_PASSWORD"


def database_url_from_env() -> str:
    url = os.environ.get(DATABASE_URL_ENV)
    if not url:
        raise RuntimeError(f"Set {DATABASE_URL_ENV} to run migrations from the alembic CLI")
    return url


@dataclass(frozen=True)
class RuntimeRole:
    """The login a service uses at runtime, confined to its own schema."""

    name: str
    password: str

    def __repr__(self) -> str:
        return f"RuntimeRole(name={self.name!r})"


def runtime_role_from_env() -> RuntimeRole | None:
    """The runtime role a deployment named, if it named one.

    Both variables or neither: a role with no password could not log in, and
    a password with no role would be silently ignored, so either half alone
    stops the run and says which is missing.
    """
    name = os.environ.get(RUNTIME_ROLE_ENV, "")
    password = os.environ.get(RUNTIME_PASSWORD_ENV, "")
    if not name and not password:
        return None
    if not name or not password:
        missing = RUNTIME_ROLE_ENV if not name else RUNTIME_PASSWORD_ENV
        raise RuntimeError(
            f"{missing} is unset. Set both {RUNTIME_ROLE_ENV} and {RUNTIME_PASSWORD_ENV} "
            "for services to connect as their own role, or neither to keep one role."
        )
    return RuntimeRole(name=name, password=password)
