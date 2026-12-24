"""What Lab says about itself, and how a user names a model for it.

Lab keeps one model resident and lets users choose which, so the web app
needs three things from it: which model is loaded, whether a switch to
another one is under way, and what this deployment lets a user choose.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from primer_contracts.base import WireModel

REPOSITORY_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$"


class HubModel(WireModel):
    """A model on the Hugging Face hub, or the operator's mirror of it."""

    source: Literal["hub"] = "hub"
    repository: str = Field(pattern=REPOSITORY_PATTERN, examples=["Qwen/Qwen3-4B"])
    revision: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$",
        description="Branch, tag, or commit; the repository's default branch when unset",
    )


class LocalModel(WireModel):
    """A directory the operator placed in Lab's weights volume."""

    source: Literal["local"] = "local"
    path: str = Field(
        min_length=1,
        max_length=255,
        description="Relative to the weights volume; it cannot leave it",
        examples=["my-finetune"],
    )


ModelReference = Annotated[HubModel | LocalModel, Field(discriminator="source")]


class LoadModelRequest(WireModel):
    model: ModelReference


class SaeStatus(WireModel):
    """The sparse autoencoders attached to the resident model, if any.

    Fetched after the model loads, so the model is usable while they
    download; until they are ready an inspection reads no features.
    """

    repository: str = Field(pattern=REPOSITORY_PATTERN)
    commit: str | None = None
    state: Literal["fetching", "ready", "failed"]
    error: str | None = Field(default=None, max_length=2000)
    width: int | None = Field(default=None, ge=1)
    k: int | None = Field(default=None, ge=1)
    layers: list[int] = Field(default_factory=list)
    labelled: int = Field(default=0, ge=0)
    labels_error: str | None = Field(default=None, max_length=2000)


class TranscoderStatus(WireModel):
    """The transcoders an attribution graph is built from, if any.

    Fetched after the model loads, like SAEs, and much larger: a set for
    Qwen3-4B is about 60 GB. A graph cannot be built until they are ready.
    """

    repository: str = Field(pattern=REPOSITORY_PATTERN)
    commit: str | None = None
    state: Literal["fetching", "ready", "failed"]
    error: str | None = Field(default=None, max_length=2000)
    width: int | None = Field(default=None, ge=1)


class LabModelStatus(WireModel):
    """The resident model, as a user choosing what to inspect needs it."""

    reference: ModelReference
    commit: str | None = None
    architecture: str
    device: Literal["cpu", "cuda"]
    dtype: str
    num_layers: int = Field(ge=1)
    saes: SaeStatus | None = None
    transcoders: TranscoderStatus | None = None


class ModelSwitch(WireModel):
    """A change of model that has been asked for and has not finished."""

    reference: ModelReference
    state: Literal["fetching", "loading", "failed"]
    error: str | None = Field(default=None, max_length=2000)


class LabStatus(WireModel):
    ready: bool
    model: LabModelStatus | None
    switch: ModelSwitch | None
    can_choose_model: bool
    max_model_bytes: int = Field(ge=1)
    queue_depth: int = Field(ge=0)
    max_prompt_tokens: int = Field(ge=1)
    max_new_tokens: int = Field(ge=1)
    experiment_retention_days: int | None = Field(default=None, ge=1)
    graph_max_prompt_tokens: int | None = Field(default=None, ge=1)
