"""Rendering the Helm chart for the policy tests in this directory."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm" / "primer"


BASE_VALUES = [
    "postgresql.existingSecret=primer-postgres",
    "rabbitmq.existingSecret=primer-rabbitmq",
    "auth.oidc.issuerUrl=https://idp.example.com/",
    "auth.oidc.clientId=primer",
    "auth.oidc.existingSecret=primer-oidc",
    "inference.chat.baseUrl=http://model/v1",
    "inference.chat.model=chat-model",
    "ingress.host=primer.example.com",
]


def render(*overrides: str) -> list[dict[str, Any]]:
    if shutil.which("helm") is None:
        pytest.skip("helm is not installed")
    command = ["helm", "template", "primer", str(CHART)]
    for value in [*BASE_VALUES, *overrides]:
        command += ["--set", value]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode != 0:
        pytest.fail(f"helm template failed:\n{result.stderr}")
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def refusal(*overrides: str) -> str:
    """The message from a render the chart is supposed to refuse."""
    if shutil.which("helm") is None:
        pytest.skip("helm is not installed")
    command = ["helm", "template", "primer", str(CHART)]
    for value in [*BASE_VALUES, *overrides]:
        command += ["--set", value]
    result = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603
    if result.returncode == 0:
        pytest.fail("the chart rendered a configuration it should have refused")
    return result.stderr


def of_kind(manifests: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in manifests if doc.get("kind") == kind]


def named(manifests: list[dict[str, Any]], kind: str, suffix: str) -> dict[str, Any]:
    for doc in of_kind(manifests, kind):
        if doc["metadata"]["name"].endswith(suffix):
            return doc
    pytest.fail(f"no {kind} ending in {suffix}")


def containers(deployment: dict[str, Any]) -> list[dict[str, Any]]:
    return deployment["spec"]["template"]["spec"]["containers"]


def workloads(manifests: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every pod-bearing manifest, by name, whatever kind it is."""
    found: dict[str, dict[str, Any]] = {}
    for doc in manifests:
        if doc.get("kind") in ("Deployment", "StatefulSet", "Job"):
            found[doc["metadata"]["name"]] = doc
    return found


def secrets_mounted(workload: dict[str, Any]) -> set[str]:
    names = set()
    for container in containers(workload):
        for source in container.get("envFrom") or []:
            name = source.get("secretRef", {}).get("name")
            if name:
                names.add(name)
    return names


def env_of(deployment: dict[str, Any]) -> dict[str, str]:
    return {entry["name"]: entry.get("value", "") for entry in containers(deployment)[0]["env"]}


def component_of(workload: dict[str, Any]) -> str:
    return workload["spec"]["template"]["metadata"]["labels"]["app.kubernetes.io/component"]


def policies(manifests: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every NetworkPolicy, keyed by the component it protects.

    Keyed by what it selects rather than by its name, because what matters
    about a policy is which pods it lands on. The floor - the one selecting
    everything - is keyed as "all".
    """
    found: dict[str, dict[str, Any]] = {}
    for policy in of_kind(manifests, "NetworkPolicy"):
        selector = policy["spec"]["podSelector"].get("matchLabels", {})
        found[selector.get("app.kubernetes.io/component", "all")] = policy
    return found


def allowed_into(policy: dict[str, Any]) -> set[str]:
    """The components a policy lets in, by label."""
    sources = set()
    for rule in policy["spec"].get("ingress") or []:
        for peer in rule.get("from") or []:
            labels = peer.get("podSelector", {}).get("matchLabels", {})
            if "app.kubernetes.io/component" in labels:
                sources.add(labels["app.kubernetes.io/component"])
            elif "namespaceSelector" in peer:
                sources.add("*")
    return sources


def budgets(manifests: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every PodDisruptionBudget, keyed by the component it protects."""
    return {
        policy["spec"]["selector"]["matchLabels"]["app.kubernetes.io/component"]: policy
        for policy in of_kind(manifests, "PodDisruptionBudget")
    }
