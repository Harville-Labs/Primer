"""Committing before the client is told the write succeeded.

FastAPI closes a `yield` dependency's teardown *after* the response has been
sent, so a session that commits there commits after the client already has
its 201. The client is then entitled to read its own write back and not find
it - which is exactly what a UI does when it refreshes a list after an
upload, and exactly why documents, deleted conversations and newly created
libraries all appeared to need a manual refresh.

The gap is small and entirely real: measured against a running stack, a
document was absent from its library's listing for about three seconds after
the upload returned 201.

Done as a route class rather than an `await session.commit()` at the end of
each write handler. There is no way to forget this one, and the failure mode
of forgetting the other kind is a route that silently goes back to being
eventually consistent - which is the bug, and it took a while to find once.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

SESSION_STATE = "primer_session"


class DurableRoute(APIRoute):
    """Commits the request's session before its response goes out.

    The endpoint has returned by the time this runs, but the exit stack
    holding the session is still open and the response has not been
    transmitted - which is the one moment where committing changes the
    guarantee the status code makes.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def durable(request: Request) -> Response:
            response = await handler(request)
            session = getattr(request.state, SESSION_STATE, None)
            if session is not None and session.in_transaction():
                await session.commit()
            return response

        return durable
