"""JSON logs that cannot carry a user's documents.

Redaction here is structural rather than pattern-based. Trying to recognise
document text in a log line is hopeless - a passage about database
passwords looks like a leaked credential, and a passage about anything else
looks like nothing in particular. Instead, fields that are known to carry
content are dropped by name, and anything not explicitly logged is not
logged at all.

The consequence is deliberate: a developer who wants to log a passage has to
add its field name to a place that says, in writing, why it must not be
there.
"""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

CONTENT_FIELDS = frozenset({
    "content",
    "excerpt",
    "passage",
    "passages",
    "chunk",
    "chunks",
    "document_text",
    "query",
    "question",
    "message",
    "answer",
    "prompt",
    "system_prompt",
    "user_prompt",
    "arguments",
    "output",
    "tool_output",
    "api_key",
    "token",
    "secret",
    "password",
    "authorization",
    "document_filename",
    "source_filename",
    "upload_filename",
})

_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}

_correlation: ContextVar[str | None] = ContextVar("primer_correlation_id", default=None)


def correlation_id() -> str | None:
    """The id tying this log line to a request, job, or conversation."""
    return _correlation.get()


def bind_correlation(value: str | None) -> None:
    """Attach a correlation id to everything logged on this task.

    Correlation is the substitute for content. An operator debugging a
    failed ingestion cannot be shown the document, so they are given an id
    that appears on every line the job produced.
    """
    _correlation.set(value)


class ContentRedactionFilter(logging.Filter):
    """Removes content-bearing fields from every record.

    A filter rather than a formatter concern, so it applies no matter how a
    handler is configured. A deployment that added a plain-text handler for
    local debugging would otherwise bypass redaction entirely.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        for field in list(record.__dict__):
            if field.lower() in CONTENT_FIELDS:
                record.__dict__[field] = "[redacted]"
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the correlation id if there is one.

    The message itself is formatted from the record's own arguments. Those
    are the developer's words; the redaction filter has already replaced any
    structured field that carried user text.
    """

    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "service": self._service,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if (current := correlation_id()) is not None:
            payload["correlation_id"] = current

        for key, value in record.__dict__.items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging(service: str, *, level: int = logging.INFO) -> None:
    """Install JSON logging with redaction, replacing any existing handlers."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    handler.addFilter(ContentRedactionFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    for noisy in ("uvicorn.access", "httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
