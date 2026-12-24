from __future__ import annotations

from uuid import UUID

from primer_service.identity import user_id_for_subject


def test_a_subject_keeps_the_user_id_that_owns_its_libraries() -> None:
    assert user_id_for_subject("alice") == UUID("dceaafaf-9aed-5db7-a67e-f94174709bb3")
