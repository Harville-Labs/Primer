"""Static assertions over the rendered Helm chart.

These render the templates and read the result, rather than deploying
anything. What they guard is the set of mistakes that stay invisible until
someone is already relying on the deployment: a service reachable that
should not be, an identity header believed that should have been stripped, a
secret written into a manifest."""

from __future__ import annotations

import json
from typing import Any

from chart import containers, env_of, named, of_kind, render, secrets_mounted, workloads


def test_no_service_is_exposed_outside_the_cluster(manifests: list[dict[str, Any]]) -> None:
    """Control trusts its identity headers.

    Anything that could reach it directly could set those headers itself and
    be any user, so every service is ClusterIP and the ingress is the only
    way in. This is the single most important assertion in this file.
    """
    services = of_kind(manifests, "Service")
    # Guard against a vacuous pass: rendering nothing would satisfy the loop.
    assert len(services) >= 4

    for service in services:
        assert service["spec"]["type"] == "ClusterIP", service["metadata"]["name"]


def test_the_ingress_strips_inbound_identity_headers(manifests: list[dict[str, Any]]) -> None:
    """A request arriving with its own X-Auth-Request-User must not keep it."""
    ingress = of_kind(manifests, "Ingress")[0]
    snippet = ingress["metadata"]["annotations"][
        "nginx.ingress.kubernetes.io/configuration-snippet"
    ]

    for header in (
        "X-Auth-Request-User",
        "X-Auth-Request-Email",
        "X-Auth-Request-Groups",
        "X-Forwarded-User",
    ):
        assert header in snippet, f"{header} is not stripped"
    assert "more_clear_input_headers" in snippet


def test_the_ingress_routes_only_to_the_authenticating_proxy(
    manifests: list[dict[str, Any]],
) -> None:
    """No path reaches Control, Chat, or Retrieval directly."""
    ingress = of_kind(manifests, "Ingress")[0]
    backends = {
        path["backend"]["service"]["name"]
        for rule in ingress["spec"]["rules"]
        for path in rule["http"]["paths"]
    }

    assert backends == {"primer-primer-auth"}


def test_streaming_is_not_buffered(manifests: list[dict[str, Any]]) -> None:
    """Buffering would hold every token until the answer finished."""
    annotations = of_kind(manifests, "Ingress")[0]["metadata"]["annotations"]
    assert annotations["nginx.ingress.kubernetes.io/proxy-buffering"] == "off"


def test_every_pod_runs_unprivileged(manifests: list[dict[str, Any]]) -> None:
    deployments = of_kind(manifests, "Deployment")
    assert len(deployments) >= 6

    for deployment in deployments:
        pod = deployment["spec"]["template"]["spec"]
        assert pod["securityContext"]["runAsNonRoot"] is True, deployment["metadata"]["name"]
        for container in containers(deployment):
            security = container["securityContext"]
            assert security["allowPrivilegeEscalation"] is False
            assert security["readOnlyRootFilesystem"] is True
            assert security["capabilities"]["drop"] == ["ALL"]


NOT_CREDENTIALS = frozenset({"PRIMER_CHAT_CHARACTERS_PER_TOKEN"})


def test_no_credential_is_written_into_a_manifest(manifests: list[dict[str, Any]]) -> None:
    """A value in a manifest is a value in `kubectl get deployment -o yaml`."""
    for deployment in of_kind(manifests, "Deployment"):
        for container in containers(deployment):
            for entry in container.get("env", []):
                if entry["name"] in NOT_CREDENTIALS:
                    continue
                if entry["name"].endswith(("_TOKEN", "_API_KEY", "_SECRET", "_URL")):
                    if entry["name"].endswith("_URL") and "value" in entry:
                        # Service URLs and model endpoints are not secrets.
                        continue
                    assert "value" not in entry, f"{entry['name']} is inlined"
                    assert "valueFrom" in entry


def test_the_database_url_comes_from_a_secret(manifests: list[dict[str, Any]]) -> None:
    control = named(manifests, "Deployment", "-control")
    entry = next(e for e in containers(control)[0]["env"] if e["name"] == "PRIMER_DATABASE_URL")

    assert entry["valueFrom"]["secretKeyRef"]["name"] == "primer-postgres"


def test_migrations_run_once_per_release_not_once_per_pod(
    manifests: list[dict[str, Any]],
) -> None:
    """Three replicas racing to alter one schema is what a hook avoids."""
    jobs = of_kind(manifests, "Job")
    assert len(jobs) == 3

    for job in jobs:
        annotations = job["metadata"]["annotations"]
        assert annotations["helm.sh/hook"] in {
            "pre-install,pre-upgrade",
            "post-install,post-upgrade",
        }
        assert job["spec"]["template"]["spec"]["restartPolicy"] == "Never"

    for deployment in of_kind(manifests, "Deployment"):
        assert "initContainers" not in deployment["spec"]["template"]["spec"]


def test_every_schema_the_deployment_needs_is_migrated(
    manifests: list[dict[str, Any]],
) -> None:
    """Control and Chat in PostgreSQL, and the graph. Retrieval keeps nothing
    in PostgreSQL, so a SQL job for it would migrate a schema nothing reads."""
    jobs = [containers(job)[0] for job in of_kind(manifests, "Job")]
    sql = {job["workingDir"] for job in jobs if job["command"][0] == "alembic"}
    graph = [job for job in jobs if job["command"][-1] == "primer_retrieval.graph_schema"]

    assert sql == {"/app/services/control-api", "/app/services/chat"}
    assert len(graph) == 1


def test_liveness_and_readiness_differ(manifests: list[dict[str, Any]]) -> None:
    """Restarting a pod because PostgreSQL blipped is when it helps least."""
    control = containers(named(manifests, "Deployment", "-control"))[0]

    assert control["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert control["readinessProbe"]["httpGet"]["path"] == "/health/ready"


def test_every_pod_gets_a_writable_home_on_a_read_only_root(
    manifests: list[dict[str, Any]],
) -> None:
    """Several libraries create a cache directory under $HOME on import."""
    for name in ("-control", "-chat", "-retrieval", "-worker-parse"):
        deployment = named(manifests, "Deployment", name)
        mounts = {m["mountPath"] for m in containers(deployment)[0]["volumeMounts"]}
        # Container paths, not host paths: the read-only root is the point.
        assert {"/tmp", "/home/primer"} <= mounts, name  # noqa: S108


def test_the_proxy_uses_pkce_and_secure_cookies(manifests: list[dict[str, Any]]) -> None:
    """A leaked authorization code should not be enough to finish a sign-in."""
    args = containers(named(manifests, "Deployment", "-auth"))[0]["args"]

    assert "--code-challenge-method=S256" in args
    assert "--cookie-secure=true" in args
    assert "--cookie-httponly=true" in args


def test_the_proxy_sets_the_headers_primer_reads(manifests: list[dict[str, Any]]) -> None:
    """--pass-user-headers, not --set-xauthrequest.

    The latter sets X-Auth-Request-* on oauth2-proxy's own /oauth2/auth
    response, for the nginx auth_request / Traefik ForwardAuth pattern this
    deployment does not use. In --upstream reverse-proxy mode it forwards
    nothing; --pass-user-headers is what actually reaches Primer.
    """
    args = containers(named(manifests, "Deployment", "-auth"))[0]["args"]
    assert "--pass-user-headers=true" in args
    assert "--set-xauthrequest=true" not in args


def test_disabling_auth_removes_the_proxy_entirely() -> None:
    """Not a proxy in a permissive mode: no proxy at all, so there is no
    half-configured edge that looks like it is authenticating."""
    manifests = render("auth.mode=disabled")
    names = [d["metadata"]["name"] for d in of_kind(manifests, "Deployment")]

    assert not any(name.endswith("-auth") for name in names)


def test_the_internal_token_is_generated_not_configured(
    manifests: list[dict[str, Any]],
) -> None:
    """Primer's own cluster-internal credential means nothing outside this
    release, so it is generated rather than asked of the operator."""
    secrets = of_kind(manifests, "Secret")
    assert len(secrets) == 1
    assert "internal-token" in secrets[0]["data"]


def test_object_storage_credentials_reach_only_what_opens_a_file() -> None:
    """Control and the ingestion workers, and nothing else.

    Retrieval, Chat and the web app never open a source object. Handing them
    the object store's credentials would widen what a compromise of any of
    them reaches, for no capability they use.
    """
    rendered = render("sourceStore.existingSecret=primer-object-store")

    holders = {
        name
        for name, workload in workloads(rendered).items()
        if "primer-object-store" in secrets_mounted(workload)
    }

    assert holders, "the source store secret reached nothing at all"
    assert all(name.endswith("-control") or "-worker-" in name for name in holders), (
        f"object storage credentials reached something that does not read the store: {holders}"
    )
    assert any(name.endswith("-control") for name in holders)
    assert sum("-worker-" in name for name in holders) >= 2, (
        "both ingestion workers open source objects: parse reads them and embed writes artifacts"
    )


def test_object_storage_credentials_are_absent_until_configured(
    manifests: list[dict[str, Any]],
) -> None:
    """No secret named, nothing mounted: the default chart references none."""
    for name, workload in workloads(manifests).items():
        assert secrets_mounted(workload) == set(), f"{name} mounts a secret nothing configured"


def test_extra_environment_reaches_primer_workloads() -> None:
    """The escape hatch, so a missing setting does not need a fork."""
    rendered = render(
        "extraEnv[0].name=HTTPS_PROXY", "extraEnv[0].value=http://proxy.internal:3128"
    )

    carrying = {
        name
        for name, workload in workloads(rendered).items()
        for container in containers(workload)
        if any(entry.get("name") == "HTTPS_PROXY" for entry in container.get("env") or [])
    }

    assert {"control", "chat", "retrieval"} <= {name.rsplit("-", 1)[-1] for name in carrying}


def test_the_context_window_is_configurable_without_a_fork(
    manifests: list[dict[str, Any]],
) -> None:
    """Every model has a different window, and the chart has to say so."""
    env = env_of(named(manifests, "Deployment", "-chat"))

    assert env["PRIMER_CHAT_CONTEXT_TOKENS"] == "8192"
    assert env["PRIMER_CHAT_REPLY_TOKENS"] == "1024"
    assert env["PRIMER_CHAT_HISTORY_MESSAGES"] == "20"
    # A conversation that outgrows the window is summarized rather than
    # forgotten, and an operator has to be able to say otherwise.
    assert env["PRIMER_CHAT_COMPACT_HISTORY"] == "true"
    # Nothing named, nothing claimed: an empty map would be a JSON literal
    # the service has to parse for no reason.
    assert "PRIMER_CHAT_MODEL_CONTEXT_TOKENS" not in env


def test_a_models_context_window_reaches_chat() -> None:
    """JSON to the service, so the chart has to encode it."""
    rendered = render("inference.chat.modelContextTokens.long-model=131072")
    env = env_of(named(rendered, "Deployment", "-chat"))

    assert json.loads(env["PRIMER_CHAT_MODEL_CONTEXT_TOKENS"]) == {"long-model": 131072}


def test_logprobs_are_off_until_declared(manifests: list[dict[str, Any]]) -> None:
    """Scoring trusts the declaration, so a default of true would be a claim."""
    env = env_of(named(manifests, "Deployment", "-chat"))

    assert env["PRIMER_CHAT_SUPPORTS_LOGPROBS"] == "false"
    assert env["PRIMER_CHAT_SUPPORTS_PROMPT_LOGPROBS"] == "false"


def test_declaring_prompt_logprobs_reaches_chat() -> None:
    rendered = render("inference.chat.supportsPromptLogprobs=true")
    env = env_of(named(rendered, "Deployment", "-chat"))

    assert env["PRIMER_CHAT_SUPPORTS_PROMPT_LOGPROBS"] == "true"
    assert env["PRIMER_CHAT_SUPPORTS_LOGPROBS"] == "false"
