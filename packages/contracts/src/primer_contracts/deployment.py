"""How a deployment is wired, as an administrator needs to see it.

Reported rather than inferred. An operator debugging a self-hosted install
otherwise has to read a values file and several sets of container logs to
learn what Primer was pointed at and which of it is answering.

No credential appears in any of these, not even masked: a URL carrying one
is reported with that part removed, because a masked secret still says how
long it was and a screenshot of a settings page is a thing people paste into
issues.
"""

from __future__ import annotations

from pydantic import Field

from primer_contracts.base import WireModel


class DependencyStatus(WireModel):
    """One thing this deployment talks to."""

    name: str = Field(min_length=1, max_length=64)
    url: str | None = Field(default=None, max_length=2000)
    reachable: bool
    detail: str = Field(max_length=500)


class DeploymentStatus(WireModel):
    """The deployment's own wiring, and how much of it is answering."""

    auth_mode: str = Field(max_length=32)
    admin_group: str | None = Field(default=None, max_length=200)
    dependencies: tuple[DependencyStatus, ...] = ()
    vision_configured: bool = False
