"""Chat configuration.

Chat holds its own database credentials and its own schema. It shares a
PostgreSQL instance with Control but not a migration history, so the two can
be released independently.
"""

from __future__ import annotations

from typing import Self

from primer_contracts.images import ImageCapabilities
from primer_service.identity import IdentitySettings
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from primer_chat.budget import CHARACTERS_PER_TOKEN
from primer_chat.tool_config import ToolConfiguration


class Settings(BaseSettings, IdentitySettings):
    """Deployment configuration for the Chat service."""

    model_config = SettingsConfigDict(env_prefix="PRIMER_", extra="forbid", env_ignore_empty=True)

    database_url: str = Field(
        default="postgresql+asyncpg://primer:primer@localhost:5432/primer",
        description="PostgreSQL URL; migrations are applied out of band, never at startup",
    )

    control_url: str = Field(default="http://control-api:8000")
    retrieval_url: str = Field(default="http://retrieval:8000")
    service_token: SecretStr | None = Field(
        default=None,
        description="Credential presented to Control and Retrieval",
    )
    request_timeout_seconds: float = Field(default=30.0, gt=0)

    chat_base_url: str | None = Field(default=None)
    chat_model: str | None = Field(default=None)
    chat_api_key: SecretStr | None = Field(default=None)
    chat_timeout_seconds: float = Field(default=120.0, gt=0)
    chat_supports_logprobs: bool = Field(
        default=False,
        description="The endpoint returns logprobs and top_logprobs on a chat completion",
    )
    chat_supports_prompt_logprobs: bool = Field(
        default=False,
        description="The endpoint scores supplied text, through echo on /completions (vLLM)",
    )

    images_base_url: str | None = Field(default=None)
    images_api_key: SecretStr | None = Field(default=None)
    tools: ToolConfiguration = Field(default_factory=ToolConfiguration)
    images_capabilities: ImageCapabilities | None = Field(default=None)
    images_timeout_seconds: float = Field(default=300.0, gt=0)

    retrieval_limit: int = Field(
        default=8,
        ge=1,
        le=50,
        description="Passages retrieved per question; bounds prompt size and cost",
    )
    chat_history_messages: int = Field(
        default=20,
        ge=0,
        le=200,
        description="Prior messages replayed to the model; 0 answers each question alone",
    )
    chat_context_tokens: int = Field(
        default=8192,
        ge=1024,
        description="Context window assumed for a model with no entry in chat_model_context_tokens",
    )
    chat_model_context_tokens: dict[str, int] = Field(default_factory=dict)
    chat_reply_tokens: int = Field(
        default=1024,
        ge=64,
        description="Held back from the window for the answer itself",
    )
    chat_characters_per_token: float = Field(default=CHARACTERS_PER_TOKEN, gt=0.5, le=8.0)
    chat_compact_history: bool = Field(
        default=True,
        description="Summarize the turns that no longer fit instead of dropping them",
    )
    chat_summary_tokens: int = Field(
        default=512,
        ge=64,
        le=4096,
        description="Space reserved for the summary of compacted turns",
    )
    heartbeat_seconds: float = Field(
        default=15.0,
        gt=0,
        description="Idle keepalive, so a proxy does not close a slow stream",
    )

    @model_validator(mode="after")
    def _images_are_declared_somewhere(self) -> Self:
        if self.images_base_url and self.images_capabilities is None:
            raise ValueError(
                "PRIMER_IMAGES_BASE_URL is set but PRIMER_IMAGES_CAPABILITIES is not. "
                "Declare the models, operations and sizes the endpoint serves, as JSON."
            )
        if self.images_capabilities is not None and not (
            self.images_base_url or self.chat_base_url
        ):
            raise ValueError(
                "PRIMER_IMAGES_CAPABILITIES is set but there is no endpoint to make images "
                "with. Set PRIMER_IMAGES_BASE_URL, or PRIMER_CHAT_BASE_URL if one server does both."
            )
        return self

    def context_tokens(self, model: str | None) -> int:
        """The window to fit a prompt into, for whichever model will answer."""
        name = model or self.chat_model
        if name is None:
            return self.chat_context_tokens
        return self.chat_model_context_tokens.get(name, self.chat_context_tokens)

    def resolve_model(self, requested: str | None) -> str | None:
        """The model to use: what was asked for, or the configured default.

        Primer keeps no list of its own to check a name against - `/models`
        already told the caller everything the providers serve, so a name
        that reaches here came from that list. What an endpoint does with a
        name it no longer recognizes is the same failure as any other model
        error, handled where those already are.

        None when neither is set, which a deployment configuring no default
        is entitled to be: the caller picked from a list it was given, and a
        deployment need not have an opinion about what to do when nobody did.

        The trailing `or None` is what makes that true in practice. An unset
        environment variable arrives as an empty string rather than as None,
        and an empty string is a value: it flowed through the caller's
        `is not None` check as though a model had been named, and was sent to
        the endpoint, which answered `Model '' not found`. So a deployment
        that had configured no model got a 404 instead of the catalog default
        it was entitled to - and the fix looked like setting the variable,
        which is exactly the requirement this was meant to remove.
        """
        return requested or self.chat_model or None

    settings_encryption_key: SecretStr | None = Field(default=None)
