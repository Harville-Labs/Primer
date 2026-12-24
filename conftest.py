"""Repository-wide pytest configuration."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

CONTAINER_DIRECTORIES = {"integration", "vector_conformance"}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark everything that starts a container automatically.

    These tests run real PostgreSQL, Qdrant and Neo4j, so a contributor without
    Docker can run `pytest -m "not integration"`. CI runs the whole suite.
    """
    for item in items:
        if CONTAINER_DIRECTORIES & set(Path(str(item.fspath)).parts):
            item.add_marker("integration")


@pytest.fixture
def unused_port() -> int:
    """A port nothing is listening on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
