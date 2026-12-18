from __future__ import annotations

from typing import Any

import pytest
from chart import render


@pytest.fixture(scope="module")
def manifests() -> list[dict[str, Any]]:
    return render()
