"""The identity boundary: edge-trusted headers in, internal principal out."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from primer_service.identity import LOCAL_SUBJECT
from pydantic import ValidationError

from primer_control.app import create_app
from primer_control.config import Settings


def test_disabled_auth_ignores_spoofed_header(disabled_client: TestClient) -> None:
    response = disabled_client.get("/api/v1/me", headers={"X-Auth-Request-User": "attacker"})
    assert response.status_code == 200
    assert response.json()["subject"] == LOCAL_SUBJECT


def test_disabled_auth_is_stable_across_requests(disabled_client: TestClient) -> None:
    first = disabled_client.get("/api/v1/me").json()
    second = disabled_client.get("/api/v1/me").json()
    assert first["user_id"] == second["user_id"]


def test_disabled_auth_ignores_spoofed_groups(disabled_client: TestClient) -> None:
    response = disabled_client.get(
        "/api/v1/me", headers={"X-Auth-Request-Groups": "admins,operators"}
    )
    assert response.json()["groups"] == []


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_oidc_mode_refuses_identity_not_forwarded_by_the_web_app(token: str | None) -> None:
    """A header naming a subject is not enough; the web app's credential is.

    The proxy strips inbound identity headers at the edge, but anything inside
    the cluster could reach Control directly and name anyone. Without this, a
    worker or a compromised pod could act as any user.
    """
    headers = {"X-Forwarded-User": "someone-else"}
    if token is not None:
        headers["X-Primer-Web-Token"] = token
    with TestClient(create_app(Settings(auth_mode="oidc"))) as client:
        response = client.get("/api/v1/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["code"] == "identity_invalid"


def test_oidc_mode_refuses_to_start_without_a_web_token() -> None:
    with pytest.raises(ValidationError, match="PRIMER_WEB_TOKEN"):
        Settings(auth_mode="oidc", web_token=None)


def test_oidc_mode_requires_trusted_subject(oidc_client: TestClient) -> None:
    response = oidc_client.get("/api/v1/me")
    assert response.status_code == 401
    assert response.json()["code"] == "identity_missing"


def test_oidc_mode_rejects_a_blank_subject(oidc_client: TestClient) -> None:
    response = oidc_client.get("/api/v1/me", headers={"X-Forwarded-User": "   "})
    assert response.status_code == 401
    assert response.json()["code"] == "identity_missing"


def test_oidc_mode_maps_the_edge_subject(oidc_client: TestClient) -> None:
    response = oidc_client.get(
        "/api/v1/me",
        headers={
            "X-Forwarded-User": "oidc-subject-1",
            "X-Forwarded-Email": "researcher@example.edu",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["subject"] == "oidc-subject-1"
    assert body["email"] == "researcher@example.edu"


def test_oidc_user_ids_are_stable_per_subject_and_distinct_across_subjects(
    oidc_client: TestClient,
) -> None:
    def user_id(subject: str) -> str:
        return oidc_client.get("/api/v1/me", headers={"X-Forwarded-User": subject}).json()[
            "user_id"
        ]

    assert user_id("subject-a") == user_id("subject-a")
    assert user_id("subject-a") != user_id("subject-b")


def test_oidc_mode_splits_groups_on_the_configured_delimiter(oidc_client: TestClient) -> None:
    response = oidc_client.get(
        "/api/v1/me",
        headers={
            "X-Forwarded-User": "oidc-subject-1",
            "X-Forwarded-Groups": " researchers , students ,, ",
        },
    )
    assert response.json()["groups"] == ["researchers", "students"]


def test_oidc_mode_rejects_an_unconfigured_subject_header() -> None:
    with pytest.raises(ValidationError):
        Settings(auth_mode="oidc", subject_header="")
