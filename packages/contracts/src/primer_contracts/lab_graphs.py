"""Attribution graphs: which features carried a prompt to the token the model predicted.

A graph is built from a model and a set of transcoders - one per layer,
each trained to stand in for that layer's MLP with sparse features - by
circuit-tracer. Lab does not import circuit-tracer: it needs an older
`transformers` than Lab runs on, so a separate program builds the graph and
Lab talks to it with `GraphBuild` and `BuiltGraph`. See ADR 0009.

`GraphRequest` and `AttributionGraph` are what the web app sends and gets.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from primer_contracts.base import WireModel
from primer_contracts.lab import VERBATIM
from primer_contracts.lab_status import LabModelStatus, TranscoderStatus

TRANSCODER_INPUT_HOOK = "mlp.hook_in"
TRANSCODER_OUTPUT_HOOK = "mlp.hook_out"

DEFAULT_NODE_THRESHOLD = 0.8
DEFAULT_EDGE_THRESHOLD = 0.98


class GraphRequest(WireModel):
    model_config = VERBATIM

    prompt: str = Field(min_length=1, max_length=4000)
    target: str | None = Field(default=None, min_length=1, max_length=100)
    node_threshold: float = Field(default=DEFAULT_NODE_THRESHOLD, ge=0, le=1)
    edge_threshold: float = Field(default=DEFAULT_EDGE_THRESHOLD, ge=0, le=1)


class GraphBuild(WireModel):
    """What Lab asks the graph builder for. Every bound here is Lab's to set."""

    model_dir: str = Field(min_length=1)
    transcoders: list[str] = Field(min_length=1)
    scan: str = Field(min_length=1)
    token_ids: list[int] = Field(min_length=1)
    target_id: int | None = Field(default=None, ge=0)
    max_feature_nodes: int = Field(ge=1)
    max_logits: int = Field(ge=1)
    max_edges: int = Field(ge=1)
    node_threshold: float = Field(ge=0, le=1)
    edge_threshold: float = Field(ge=0, le=1)
    device: Literal["cpu", "cuda"]
    dtype: Literal["float32", "bfloat16", "float16"]


class GraphNode(WireModel):
    id: str
    kind: Literal["feature", "error", "token", "logit"]
    layer: int | None = Field(default=None, ge=0)
    position: int = Field(ge=0)
    feature: int | None = Field(default=None, ge=0)
    activation: float | None = None
    influence: float = Field(ge=0, le=1)
    token: str | None = None
    probability: float | None = Field(default=None, ge=0, le=1)


class GraphEdge(WireModel):
    source: str
    target: str
    weight: float


class BuiltGraph(WireModel):
    """A pruned graph, as the builder returns it."""

    tokens: list[str]
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    dropped_edges: int = Field(ge=0)


class AttributionGraph(WireModel):
    model: LabModelStatus
    transcoders: TranscoderStatus
    graph: BuiltGraph
