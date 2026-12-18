"""The graph, PostgreSQL, and Qdrant in the Compose profile: bundled, or the operator's own."""

from __future__ import annotations

import shutil
from typing import Any

import pytest
from test_config import BASE, RESOLVE_ENV, resolve


def test_the_graph_runs_without_a_profile(compose_config: dict[str, Any]) -> None:
    """Retrieval does not start without a graph, so a plain `up` has to bring one."""
    assert "neo4j" in compose_config["services"]
    assert "migrate-graph" in compose_config["services"]


def test_the_graph_schema_is_applied_before_retrieval_starts(
    compose_config: dict[str, Any],
) -> None:
    """Retrieval writing into a graph with no constraints duplicates every entity."""
    services = compose_config["services"]

    assert services["migrate-graph"]["restart"] == "no"
    assert services["migrate-graph"]["depends_on"]["neo4j"]["condition"] == "service_healthy"
    waits = services["retrieval"]["depends_on"]["migrate-graph"]
    assert waits["condition"] == "service_completed_successfully"
    assert waits["required"] is True
    for name in ("retrieval", "migrate-graph"):
        environment = services[name]["environment"]
        assert environment["PRIMER_GRAPH_URL"] == "bolt://neo4j:7687"
        assert environment["PRIMER_GRAPH_PASSWORD"] == RESOLVE_ENV["PRIMER_GRAPH_PASSWORD"]
    assert (
        services["neo4j"]["environment"]["NEO4J_AUTH"]
        == f"neo4j/{RESOLVE_ENV['PRIMER_GRAPH_PASSWORD']}"
    )


def test_the_graph_password_is_required() -> None:
    """Never a default, and never empty: Neo4j and Retrieval both need it."""
    text = BASE.read_text()
    assert "${PRIMER_GRAPH_PASSWORD:-" not in text
    assert text.count("${PRIMER_GRAPH_PASSWORD:?") == 2


def test_neo4j_is_not_published(compose_config: dict[str, Any]) -> None:
    """Only Retrieval and the schema step talk to it, both on the Compose network."""
    assert "ports" not in compose_config["services"]["neo4j"]


def test_your_own_neo4j_replaces_the_bundled_one() -> None:
    """No server started, and nothing waiting on one."""
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    theirs = "bolt://neo4j.example:7687"
    config = resolve(BASE, env={"PRIMER_GRAPH_URL": theirs})
    services = config["services"]

    assert "neo4j" not in services
    assert services["migrate-graph"]["depends_on"]["neo4j"]["required"] is False
    for name in ("retrieval", "migrate-graph"):
        assert services[name]["environment"]["PRIMER_GRAPH_URL"] == theirs


def test_the_index_worker_is_given_chat_to_extract_with(compose_config: dict[str, Any]) -> None:
    """Passed whole, so the worker can choose endpoint, model and key together.

    A Compose fallback per variable, `${EXTRACTION_KEY:-${CHAT_KEY}}`, would
    send the chat key to an extraction endpoint that was named without one.
    """
    environment = compose_config["services"]["worker-index"]["environment"]

    for name in ("BASE_URL", "MODEL", "API_KEY"):
        assert f"PRIMER_CHAT_{name}" in environment
        assert f"PRIMER_GRAPH_EXTRACTION_{name}" in environment
    assert "${PRIMER_GRAPH_EXTRACTION_API_KEY:-${" not in BASE.read_text()


#: An operator's own PostgreSQL, in place of the bundled one.
EXTERNAL_DATABASE_URL = "postgresql://primer:theirs@db.example:5432/primer"


def database_users(config: dict[str, Any]) -> dict[str, str]:
    return {
        name: service["environment"]["PRIMER_DATABASE_URL"]
        for name, service in config["services"].items()
        if "PRIMER_DATABASE_URL" in (service.get("environment") or {})
    }


def test_every_database_user_shares_the_bundled_url(compose_config: dict[str, Any]) -> None:
    """One plain URL, from which each service chooses its own driver."""
    users = database_users(compose_config)

    assert set(users) >= {"control", "chat", "migrate-control", "migrate-chat"}
    assert set(users.values()) == {"postgresql://primer:resolve-only@postgres:5432/primer"}
    assert "postgres" in compose_config["services"]


def test_your_own_postgresql_replaces_the_bundled_one() -> None:
    """No server started, nothing waiting on it, and no bundled password asked for."""
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    config = resolve(BASE, env={"PRIMER_DATABASE_URL": EXTERNAL_DATABASE_URL})
    users = database_users(config)

    assert "postgres" not in config["services"]
    assert set(users.values()) == {EXTERNAL_DATABASE_URL}
    for migration in ("migrate-control", "migrate-chat"):
        assert config["services"][migration]["depends_on"]["postgres"]["required"] is False


def test_retrieval_is_not_given_the_database(compose_config: dict[str, Any]) -> None:
    """Its vectors are in Qdrant and its graph in Neo4j.

    A password held by a service that never opens the database is one more
    place for it to leak from, and nothing would notice it being there.
    """
    assert "retrieval" not in database_users(compose_config)


def test_retrieval_searches_the_bundled_qdrant(compose_config: dict[str, Any]) -> None:
    services = compose_config["services"]

    assert services["retrieval"]["environment"]["PRIMER_QDRANT_URL"] == "http://qdrant:6333"
    assert services["retrieval"]["depends_on"]["qdrant"]["condition"] == "service_healthy"
    assert "ports" not in services["qdrant"]


def test_the_bundled_qdrant_reports_nothing_upstream(compose_config: dict[str, Any]) -> None:
    """Qdrant sends usage telemetry unless told not to, and Primer runs no trackers."""
    assert (
        compose_config["services"]["qdrant"]["environment"]["QDRANT__TELEMETRY_DISABLED"] == "true"
    )


def test_your_own_qdrant_replaces_the_bundled_one() -> None:
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    theirs = "https://qdrant.example:6333"
    config = resolve(BASE, env={"PRIMER_QDRANT_URL": theirs})

    assert "qdrant" not in config["services"]
    retrieval = config["services"]["retrieval"]
    assert retrieval["environment"]["PRIMER_QDRANT_URL"] == theirs
    assert retrieval["depends_on"]["qdrant"]["required"] is False
