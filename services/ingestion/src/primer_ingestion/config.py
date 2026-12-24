"""Worker configuration.

Workers hold no database credentials. Everything they may do to a job goes
through the Control API, so the only secrets here are a broker URL and the
service credential that identifies this process to Control.
"""

from __future__ import annotations

from typing import Annotated, Literal

from primer_contracts.embedding_models import find_embedding_model, tokenizer_for
from primer_storage import check_url
from pydantic import AfterValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Deployment configuration for an ingestion worker."""

    model_config = SettingsConfigDict(env_prefix="PRIMER_", extra="forbid", env_ignore_empty=True)

    broker_url: str = Field(
        default="amqp://guest:guest@localhost:5672//",
        description="RabbitMQ URL for ingestion queues",
    )
    control_url: str = Field(
        default="http://control-api:8000",
        description="Cluster-internal base URL of the Control API",
    )
    service_token: SecretStr | None = Field(
        default=None,
        description="Credential presented to the Control internal API",
    )

    request_timeout_seconds: float = Field(default=15.0, gt=0)
    heartbeat_seconds: float = Field(default=60.0, gt=0)

    source_store_url: Annotated[str, AfterValidator(check_url)] = Field(
        default="file:///var/lib/primer/sources",
        description="The same fsspec URL Control writes uploads to",
    )
    max_source_bytes: int = Field(
        default=100 * 1024 * 1024,
        ge=1,
        description="Matches Control's upload limit; workers only ever read",
    )

    retrieval_url: str = Field(
        default="http://retrieval:8000",
        description="Cluster-internal base URL of the Retrieval service",
    )
    retrieval_token: SecretStr | None = Field(
        default=None,
        description="Credential for Retrieval; falls back to service_token when unset",
    )
    retrieval_timeout_seconds: float = Field(default=120.0, gt=0)
    index_batch_size: int = Field(
        default=64,
        gt=0,
        description="Chunks per index call; bounds embedding cost lost to one timeout",
    )
    index_concurrency: int = Field(
        default=4,
        gt=0,
        description="Index calls one document has in flight at once",
    )

    enable_ocr: bool = Field(
        default=True,
        description="Read text from images and slides; off makes parsing faster and offline",
    )
    parse_device: Literal["auto", "cpu", "cuda", "mps", "xpu"] = Field(
        default="auto",
        description="Where Docling runs its models; auto uses a GPU when there is one",
    )
    parse_threads: int = Field(
        default=4,
        gt=0,
        description="CPU threads Docling's models use; match the CPU the worker is given",
    )
    max_pictures_per_document: int = Field(
        default=100,
        ge=0,
        description="How many embedded images to read or describe before giving up on the rest",
    )

    embedding_model: str | None = Field(
        default=None,
        description="The embedding model's name, as Retrieval is configured with it",
    )
    chunk_tokenizer: str | None = Field(
        default=None,
        description="Hugging Face id of the embedding model's tokenizer, so chunks fit it",
    )
    max_chunk_tokens: int = Field(
        default=512,
        gt=0,
        description="Token ceiling per chunk; ignored when no tokenizer is configured",
    )
    embedding_max_input_tokens: int | None = Field(
        default=None,
        gt=0,
        description="Longest input the embedding server accepts; chunks must fit inside it",
    )
    min_chunk_chars: int = Field(
        default=40,
        ge=0,
        description="Passages shorter than this are joined to the ones beside them",
    )
    max_chunks_per_document: int = Field(
        default=5000,
        gt=0,
        description="Refuse rather than silently index part of an enormous document",
    )
    parse_deadline_seconds: float = Field(
        default=900.0,
        gt=0,
        description="Budget for converting one document, checked between phases",
    )

    graph_extraction_base_url: str | None = Field(
        default=None,
        description="OpenAI-compatible base URL of the model that extracts the knowledge graph",
    )
    graph_extraction_model: str | None = Field(
        default=None,
        description="Model that extracts entities and relations; unset turns extraction off",
    )
    graph_extraction_api_key: SecretStr | None = Field(default=None)
    graph_extraction_timeout_seconds: float = Field(default=120.0, gt=0)
    graph_extraction_concurrency: int = Field(
        default=4,
        gt=0,
        description="Passages sent to the extraction model at once",
    )

    chat_base_url: str | None = Field(default=None)
    chat_model: str | None = Field(default=None)
    chat_api_key: SecretStr | None = Field(default=None)

    vision_base_url: str | None = Field(
        default=None,
        description="OpenAI-compatible base URL of the model that describes images",
    )
    vision_model: str | None = Field(
        default=None,
        description="Vision model that describes images and figures; unset turns it off",
    )
    vision_api_key: SecretStr | None = Field(default=None)
    vision_timeout_seconds: float = Field(default=120.0, gt=0)
    describe_figures: bool = Field(
        default=True,
        description="Ask the vision model what each figure in a document shows",
    )
    vision_concurrency: int = Field(
        default=4,
        gt=0,
        description="Figures sent to the vision model at once",
    )

    max_retries: int = Field(
        default=4,
        ge=0,
        description="Celery retries per stage; Control holds an independent hard bound",
    )
    retry_backoff_seconds: float = Field(default=10.0, gt=0)
    retry_backoff_max_seconds: float = Field(default=600.0, gt=0)

    task_time_limit_seconds: int = Field(default=1800, gt=0)
    task_soft_time_limit_seconds: int = Field(default=1500, gt=0)

    @model_validator(mode="after")
    def _derive_tokenizer(self) -> Settings:
        """Size chunks with the embedding model's tokenizer, and to fit it.

        Derived rather than configured, because the right value is not a
        preference: the tokenizer that decides where a chunk ends has to be
        the one the model reads it with. Naming it separately was a second
        setting to keep in step with the model, and the two disagreeing
        produces chunks the embedder silently truncates.
        """
        limit = self.embedding_max_input_tokens
        if limit is not None and self.max_chunk_tokens > limit:
            raise ValueError(
                f"PRIMER_MAX_CHUNK_TOKENS is {self.max_chunk_tokens}, but the embedding server "
                f"accepts at most {limit} tokens (PRIMER_EMBEDDING_MAX_INPUT_TOKENS) and refuses "
                f"longer inputs, so every batch holding a longer chunk would fail. Lower "
                f"PRIMER_MAX_CHUNK_TOKENS to {limit} or less, or start the server with a "
                f"larger limit and raise PRIMER_EMBEDDING_MAX_INPUT_TOKENS to match."
            )
        if self.embedding_model is None:
            return self
        if self.chunk_tokenizer is None:
            self.chunk_tokenizer = tokenizer_for(self.embedding_model)
        known = find_embedding_model(self.embedding_model)
        if known is not None and self.max_chunk_tokens > known.max_tokens:
            raise ValueError(
                f"PRIMER_MAX_CHUNK_TOKENS is {self.max_chunk_tokens}, but {known.model_id} "
                f"reads at most {known.max_tokens} tokens and would silently cut every "
                f"longer chunk short. Set it to {known.max_tokens} or less."
            )
        return self

    @model_validator(mode="after")
    def _extract_with_chat_model(self) -> Settings:
        """Extract with the chat model when no extraction endpoint is named.

        Chosen whole, endpoint, model and key together, and only when the
        extraction endpoint is unset. Falling back one setting at a time
        would send the chat key to an extraction endpoint named without one.
        """
        if self.graph_extraction_base_url is None and self.chat_base_url and self.chat_model:
            self.graph_extraction_base_url = self.chat_base_url
            self.graph_extraction_model = self.chat_model
            self.graph_extraction_api_key = self.chat_api_key
        return self

    @property
    def graph_extraction_enabled(self) -> bool:
        return (
            self.graph_extraction_base_url is not None and self.graph_extraction_model is not None
        )
