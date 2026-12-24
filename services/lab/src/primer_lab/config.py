"""Lab configuration, validated once at startup.

Users choose the model Lab loads; the operator decides how far that choice
reaches. See ADR 0005.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

from primer_contracts.lab_status import REPOSITORY_PATTERN, HubModel, LocalModel
from primer_service.identity import IdentitySettings
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

QWEN_SCOPE = {
    "Qwen/SAE-Res-Qwen3-1.7B-Base-W32K-L0_50": ("Qwen/Qwen3-1.7B", "Qwen/Qwen3-1.7B-Base"),
    "Qwen/SAE-Res-Qwen3.5-2B-Base-W32K-L0_50": ("Qwen/Qwen3.5-2B", "Qwen/Qwen3.5-2B-Base"),
}
QWEN3_4B_TRANSCODERS = "mwhanna/qwen3-4b-transcoders"


class Settings(BaseSettings, IdentitySettings):
    """Deployment configuration for the Lab service."""

    model_config = SettingsConfigDict(env_prefix="PRIMER_", extra="forbid", env_ignore_empty=True)

    lab_model: HubModel | LocalModel = Field(
        default=HubModel(repository="Qwen/Qwen3-1.7B"), discriminator="source"
    )
    lab_model_choice: Literal["users", "admins", "operator"] = "users"
    lab_repository_patterns: tuple[str, ...] = ("*/*",)
    lab_max_model_bytes: int = Field(default=20_000_000_000, ge=1)
    lab_saes: dict[
        Annotated[str, Field(pattern=REPOSITORY_PATTERN)],
        Annotated[str, Field(pattern=REPOSITORY_PATTERN)],
    ] = Field(
        default_factory=lambda: {
            model: saes for saes, models in QWEN_SCOPE.items() for model in models
        }
    )
    lab_feature_labels: dict[Annotated[str, Field(pattern=REPOSITORY_PATTERN)], Path] = Field(
        default_factory=dict
    )
    lab_transcoders: dict[
        Annotated[str, Field(pattern=REPOSITORY_PATTERN)],
        Annotated[str, Field(pattern=REPOSITORY_PATTERN)],
    ] = Field(default_factory=lambda: {"Qwen/Qwen3-4B": QWEN3_4B_TRANSCODERS})
    lab_max_transcoder_bytes: int = Field(default=70_000_000_000, ge=1)
    lab_graph_python: Path | None = None
    lab_graph_max_prompt_tokens: int = Field(default=64, ge=1, le=512)
    lab_graph_max_feature_nodes: int = Field(default=2048, ge=1, le=16384)
    lab_graph_max_edges: int = Field(default=2000, ge=1, le=20000)
    lab_graph_timeout_seconds: float = Field(default=240.0, gt=0, le=240)
    lab_hub_endpoint: str | None = None
    lab_weights_dir: Path = Field(
        default=Path("/models"),
        description="Holds the operator's own directories and the fetch cache under hub/",
    )
    lab_device: Literal["auto", "cpu", "cuda"] = Field(
        default="auto", description="auto uses CUDA when torch can see a GPU"
    )
    lab_dtype: Literal["auto", "float32", "bfloat16", "float16"] = Field(
        default="auto", description="auto is bfloat16 on CUDA and float32 on CPU"
    )

    lab_max_prompt_tokens: int = Field(default=512, ge=1, le=8192)
    lab_max_new_tokens: int = Field(default=128, ge=1, le=2048)
    lab_max_interventions: int = Field(default=16, ge=0, le=256)
    lab_run_timeout_seconds: float = Field(default=120.0, gt=0)
    lab_max_waiting_runs: int = Field(default=32, ge=0)

    database_url: str | None = Field(
        default=None,
        description="PostgreSQL URL; migrations are applied out of band, never at startup",
    )
    lab_experiment_retention_days: int = Field(default=90, ge=1, le=3650)


def builder_environment() -> dict[str, str]:
    """Lab's environment without Lab's own settings, for the graph builder.

    The builder is told everything it needs on stdin, and Lab's settings
    include its database URL. torch's and CUDA's own variables pass through.
    """
    return {name: value for name, value in os.environ.items() if not name.startswith("PRIMER_")}
