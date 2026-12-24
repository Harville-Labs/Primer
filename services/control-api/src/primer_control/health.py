"""Liveness and readiness.

Liveness answers only "is this process running". Readiness answers "can this
service do its job", and components register their own probes here, so a slow
dependency cannot trigger a pointless container restart.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable

DependencyCheck = Callable[[], bool]
AsyncDependencyCheck = Callable[[], Awaitable[bool]]


class DependencyRegistry:
    """Readiness checks contributed by the components a deployment enables."""

    def __init__(self) -> None:
        self._checks: dict[str, DependencyCheck | AsyncDependencyCheck] = {}

    def register(self, name: str, check: DependencyCheck) -> None:
        self._checks[name] = check

    def register_async(self, name: str, check: AsyncDependencyCheck) -> None:
        self._checks[name] = check

    async def evaluate(self) -> dict[str, bool]:
        """Run every check.

        A check answers False when its dependency is down. One that raises
        has a bug, and is left to fail the readiness request with a 500,
        which an orchestrator reads as unready too.
        """
        results: dict[str, bool] = {}
        for name, check in self._checks.items():
            outcome = check()
            if inspect.isawaitable(outcome):
                outcome = await outcome
            results[name] = bool(outcome)
        return results
