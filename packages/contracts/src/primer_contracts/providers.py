"""Inference providers a deployment can answer from.

Primer ships no model and is not tied to one endpoint. An operator may run a
vLLM on their own hardware, keep an Ollama on a workstation, and hold an
account with a hosted API, and there is no reason a user should have to pick
between those at deploy time: they are different models with different costs
and different strengths, and which one suits a question is a decision that
belongs at the moment the question is asked.

So providers are a list, not a setting. Everything here follows from that.

The one configured in the chart or the environment is in that list too,
reported as `deployment` rather than kept somewhere separate. A deployment
that has never opened the settings page still has exactly one provider and
behaves as it always did, and the interface has one kind of thing to show
rather than a special case beside a general one.

A provider may also make images. That is declared on the provider rather
than kept as a second list, because a hosted account usually serves both
and one key should be entered once; see `primer_contracts.images`.

No API key ever appears here. `api_key_set` is the only thing said about it,
because a key that a page can display is a key that a screenshot, a cache, or
a browser extension can carry away.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from primer_contracts.base import WireModel
from primer_contracts.images import ImageCapabilities

ProviderName = Annotated[str, Field(min_length=1, max_length=80)]

ProviderSource = Literal["deployment", "configured"]


class ProviderSummary(WireModel):
    """One endpoint Primer can ask, as an administrator sees it."""

    id: UUID
    name: ProviderName
    base_url: str
    enabled: bool = True
    api_key_set: bool = False
    source: ProviderSource = "configured"
    supports_logprobs: bool = False
    supports_prompt_logprobs: bool = False
    serves_chat: bool = True
    images: ImageCapabilities | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ProviderCreate(WireModel):
    """A provider being added through the settings page."""

    name: ProviderName
    base_url: str = Field(min_length=1, max_length=2000)
    api_key: str | None = Field(default=None, max_length=500)
    enabled: bool = True
    supports_logprobs: bool = False
    supports_prompt_logprobs: bool = False
    serves_chat: bool = True
    images: ImageCapabilities | None = None

    @model_validator(mode="after")
    def _serves_something(self) -> Self:
        if not self.serves_chat and self.images is None:
            raise ValueError("a provider must serve chat, make images, or both")
        return self

    @field_validator("base_url")
    @classmethod
    def _normalize(cls, value: str) -> str:
        """Trim trailing slashes and nothing else.

        Provider paths differ - Ollama and llama.cpp serve at `/v1`, some
        gateways at a prefix of their own - so only what is unambiguous is
        normalized. Rewriting the path would break every deployment whose
        URL was already right.
        """
        trimmed = value.strip().rstrip("/")
        if not trimmed:
            raise ValueError("base_url must not be empty")
        return trimmed


class ProviderUpdate(WireModel):
    """A change to a provider. Absent fields are left alone.

    `api_key` has three states rather than two, which is why it is not a
    plain optional string: absent leaves the stored key untouched, a string
    replaces it, and an empty string removes it. Without the third, a key
    could be set and never unset.

    `images` has three as well, told apart by whether the field was sent:
    absent leaves the declaration alone, null withdraws it, and a value
    replaces it whole.
    """

    name: ProviderName | None = None
    base_url: str | None = Field(default=None, max_length=2000)
    api_key: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None
    supports_logprobs: bool | None = None
    supports_prompt_logprobs: bool | None = None
    serves_chat: bool | None = None
    images: ImageCapabilities | None = None


class ProviderCheck(WireModel):
    """What happened when Primer asked a provider what it serves.

    Run on demand from the settings page, because the useful moment to learn
    that a URL is wrong is while it is still on screen being typed.
    """

    ok: bool
    detail: str = Field(max_length=500)
    models: tuple[str, ...] = ()
