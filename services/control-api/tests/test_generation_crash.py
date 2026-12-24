"""A Studio run that hits a bug still ends for the person watching it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from primer_contracts.identity import Principal
from primer_contracts.studio import StudioFailed, StudioGeneration
from primer_service.db import Database
from primer_storage import StudioStore
from sqlalchemy.exc import OperationalError

from primer_control.config import Settings
from primer_control.studio import generation


@pytest.mark.parametrize("database_down", [False, True])
async def test_a_crashed_run_is_recorded_shown_and_raised(
    monkeypatch: pytest.MonkeyPatch, tmp_path, database_down: bool
) -> None:
    async def crash(*_: object) -> AsyncIterator[None]:
        raise TypeError("a bug")
        yield

    recorded: list[str | None] = []

    async def finish(_: generation.Run, error_code: str | None) -> None:
        recorded.append(error_code)
        if database_down:
            raise OperationalError("UPDATE", {}, OSError("connection refused"))

    monkeypatch.setattr(generation, "stream_images", crash)
    monkeypatch.setattr(generation, "finish", finish)
    settings = Settings()
    run = generation.Run(
        generation_id=uuid4(),
        principal=Principal(subject="someone", user_id=uuid4()),
        body=StudioGeneration(
            provider_id=uuid4(),
            model="painter",
            operation="generate",
            prompt="a lighthouse",
            size="1024x1024",
        ),
        source=None,
        settings=settings,
        database=Database(settings.database_url),
        store=StudioStore(f"file://{tmp_path}"),
    )
    events: list[generation.StudioEvent] = []

    with pytest.raises(TypeError, match="a bug"):
        await generation.execute(run, events.append)

    assert recorded == ["internal_error"]
    assert [type(event) for event in events] == [StudioFailed]
