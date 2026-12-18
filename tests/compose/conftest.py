from __future__ import annotations

import shutil
from typing import Any

import pytest
from test_config import BASE, resolve


@pytest.fixture(scope="module")
def compose_config() -> dict[str, Any]:
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    return resolve(BASE)
