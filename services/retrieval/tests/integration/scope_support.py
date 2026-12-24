"""The scope every write and delete in these tests names."""

from __future__ import annotations

from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from primer_contracts.identity import Principal


def scope(library: UUID, version: UUID, generation: UUID) -> dict[str, Any]:
    reader = Principal(subject="reader", user_id=uuid5(NAMESPACE_URL, "reader"))
    return {
        "principal": reader.model_dump(mode="json"),
        "library_id": str(library),
        "document_version_id": str(version),
        "generation_id": str(generation),
    }
