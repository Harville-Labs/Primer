"""Retrieval configuration.

Qdrant is the only vector store. One backend means one isolation
implementation to prove correct; see docs/adr/0004-qdrant-only.md for why
pgvector was dropped rather than kept beside it.
"""

from __future__ import annotations

from typing import Literal, cast

from primer_contracts.embedding_models import find_embedding_model
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from primer_retrieval.graph import MAX_HOPS


class Settings(BaseSettings):
    """Deployment configuration for the Retrieval service."""

    model_config = SettingsConfigDict(env_prefix="PRIMER_", extra="forbid", env_ignore_empty=True)

    qdrant_url: str = Field(default="http://localhost:6333")
    qdrant_api_key: SecretStr | None = Field(default=None)
    qdrant_index: str = Field(default="primer_chunks")
    qdrant_layout: Literal["memory", "disk"] = Field(default="memory")

    embedding_model: str = Field(default="text-embedding-3-small")
    embedding_dimensions: int | None = Field(default=None, gt=0)
    embedding_query_prefix: str | None = Field(default=None)
    embedding_document_prefix: str | None = Field(default=None)
    embedding_base_url: str | None = Field(default=None)
    embedding_api_key: SecretStr | None = Field(default=None)
    embedding_timeout_seconds: float = Field(default=30.0, gt=0)
    embedding_batch_size: int = Field(default=32, ge=1, le=2048)

    rerank_base_url: str | None = Field(default=None)
    rerank_model: str = Field(default="")
    rerank_api_key: SecretStr | None = Field(default=None)
    rerank_timeout_seconds: float = Field(default=30.0, gt=0)
    rerank_candidates: int = Field(default=20, ge=1, le=200)

    min_score: float | None = Field(default=None, ge=0.0, le=1.0)

    graph_url: str
    graph_username: str = Field(default="neo4j")
    graph_password: SecretStr
    graph_database: str = Field(default="neo4j")
    graph_timeout_seconds: float = Field(default=30.0, gt=0)
    graph_hops: int = Field(default=2, ge=0, le=MAX_HOPS)
    graph_candidates: int = Field(default=20, ge=1, le=200)
    graph_community_max_mentions: int = Field(default=200_000, ge=1)
    graph_communities: int = Field(default=16, ge=1, le=100)

    @property
    def reranking_enabled(self) -> bool:
        """Both are needed. An endpoint with no model cannot be called."""
        return bool(self.rerank_base_url and self.rerank_model)

    internal_api_token: SecretStr | None = Field(
        default=None,
        description="Credential Chat presents to search and read passages; unset denies it",
    )
    worker_token: SecretStr | None = Field(
        default=None,
        description="Credential the ingestion workers present to write and delete; unset denies it",
    )

    @model_validator(mode="after")
    def _resolve_embedding_model(self) -> Settings:
        """Fill in what the model's name already says, and refuse to guess.

        Dimensions are the one setting that cannot fall back to nothing: the
        vector column is created at that width, and a wrong width surfaces
        on the first document indexed rather than here, as a failed
        document that names neither the model nor the setting. Prompts can:
        an unknown model embedded without one is worse than it could be,
        not broken.
        """
        known = find_embedding_model(self.embedding_model)
        if known is not None:
            if self.embedding_dimensions is None:
                self.embedding_dimensions = known.dimensions
            if self.embedding_query_prefix is None:
                self.embedding_query_prefix = known.query_prefix
            if self.embedding_document_prefix is None:
                self.embedding_document_prefix = known.document_prefix
            return self
        if self.embedding_dimensions is None:
            raise ValueError(
                f"Primer does not know the embedding model {self.embedding_model!r}, so "
                "PRIMER_EMBEDDING_DIMENSIONS must be set to its output width. If the model "
                "was trained with query or passage prompts, set "
                "PRIMER_EMBEDDING_QUERY_PREFIX and PRIMER_EMBEDDING_DOCUMENT_PREFIX as well; "
                "its model card lists them."
            )
        return self

    @property
    def vector_dimensions(self) -> int:
        """`embedding_dimensions`, which `_resolve_embedding_model` always sets."""
        return cast(int, self.embedding_dimensions)
