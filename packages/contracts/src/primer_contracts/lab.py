"""What a user asks Lab to read from, or do to, the resident model."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, model_validator

from primer_contracts.base import WireModel
from primer_contracts.errors import ProblemDetail
from primer_contracts.lab_status import LabModelStatus

LENS_TOP = 5
MAX_NEURONS = 32
MAX_FEATURES = 32

VERBATIM = ConfigDict(str_strip_whitespace=False)


class PromptInput(WireModel):
    model_config = VERBATIM

    prompt: str = Field(min_length=1, max_length=100_000)
    chat: bool = True


class InspectRequest(PromptInput):
    neurons: int = Field(default=8, ge=1, le=MAX_NEURONS)
    features: int = Field(default=8, ge=1, le=MAX_FEATURES)


class InspectedToken(WireModel):
    model_config = VERBATIM

    id: int = Field(ge=0)
    text: str
    special: bool


class LayerReadings(WireModel):
    """One layer's summary at every position, as parallel arrays.

    Indexed by token position first. Columns rather than an object per
    position, because a full-length prompt on a 36-layer model is about
    eighteen thousand of them, and naming every field in every one roughly
    doubles a response that is already the largest Lab sends.
    """

    residual_norm: list[float]
    lens_tokens: list[list[int]]
    lens_probabilities: list[list[float]]
    neuron_indices: list[list[int]]
    neuron_activations: list[list[float]]
    feature_indices: list[list[int]] | None = None
    feature_activations: list[list[float]] | None = None
    feature_labels: dict[int, str] | None = None


class InspectResponse(WireModel):
    """What a prompt does inside the resident model.

    Bounded by its shape: num_layers x tokens x (LENS_TOP + neurons + features)
    values, with tokens at most the deployment's max_prompt_tokens, neurons
    at most MAX_NEURONS, and features at most MAX_FEATURES.
    """

    model_config = VERBATIM

    model: LabModelStatus
    chat_template: bool = Field(description="Whether the chat template was applied")
    tokens: list[InspectedToken]
    vocabulary: dict[int, str]
    hidden_size: int = Field(ge=1)
    mlp_width: int = Field(ge=1)
    layers: list[LayerReadings]


ActivationSite = Literal["resid_post", "mlp_neuron", "mlp_out", "attn_out"]


class ActivationRequest(PromptInput):
    layer: int = Field(ge=0)
    token: int = Field(ge=0, description="Position in the inspected tokens")
    site: ActivationSite


class ActivationVector(WireModel):
    model: LabModelStatus
    layer: int
    token: int
    site: ActivationSite
    values: list[float]


InterventionSite = Literal["resid_post", "mlp_neuron", "mlp_out", "attn_out", "sae_feature"]
InterventionOp = Literal["zero", "mean", "scale", "clamp", "add"]
InterventionPositions = Literal["all", "prompt", "generated"] | tuple[int, int]

RESIDUAL_WIDTH_SITES = ("resid_post", "mlp_out", "attn_out")


MAX_EDIT_VALUE = 65_504.0


class Intervention(WireModel):
    """One edit to the forward pass, applied at every step of a generation.

    What can be checked without the model is checked here; the layer and
    index bounds depend on the model resident, and Lab checks those.
    """

    site: InterventionSite
    layer: int = Field(ge=0)
    index: int | None = Field(default=None, ge=0)
    op: InterventionOp
    value: float = Field(default=0.0, allow_inf_nan=False, ge=-MAX_EDIT_VALUE, le=MAX_EDIT_VALUE)
    vector_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    positions: InterventionPositions = "all"

    @model_validator(mode="after")
    def _well_formed(self) -> Intervention:
        if self.site == "sae_feature" and self.index is None:
            raise ValueError("an sae_feature intervention names its feature in index")
        if self.op == "clamp" and self.index is None:
            raise ValueError("clamp fixes one component at a value, so it needs an index")
        if self.vector_id is not None:
            if self.op != "add" or self.index is not None:
                raise ValueError("a steering vector is added to a whole vector: op add, no index")
            if self.site not in RESIDUAL_WIDTH_SITES:
                raise ValueError(
                    f"a steering vector is residual-width, so it goes at "
                    f"{', '.join(RESIDUAL_WIDTH_SITES)}"
                )
        elif self.op == "add" and self.index is None:
            raise ValueError("adding to a whole vector needs a vector_id to add")
        if not isinstance(self.positions, str):
            start, end = self.positions
            if not 0 <= start < end:
                raise ValueError("a span of positions is [start, end), with 0 <= start < end")
        return self


class GenerateRequest(PromptInput):
    interventions: list[Intervention] = Field(default_factory=list, max_length=256)
    max_new_tokens: int = Field(default=32, ge=1, le=2048)
    target: str | None = Field(default=None, min_length=1, max_length=200)


MAX_CHAT_TURNS = 64


class ChatTurn(WireModel):
    """One turn of a steered conversation, as the chat template reads it."""

    model_config = VERBATIM

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)


class SteeredChatRequest(WireModel):
    """The conversation so far, ending with the user's turn, and the edits to steer it with.

    Lab writes the next assistant turn twice: as the model would, and with
    the edits at every token. The assistant turns sent here are the ones
    the caller kept - in Lab's web app, the steered ones - so the unsteered
    reply is what the model would say at this point of the same
    conversation, not a second conversation of its own.
    """

    messages: list[ChatTurn] = Field(min_length=1, max_length=MAX_CHAT_TURNS)
    interventions: list[Intervention] = Field(default_factory=list, max_length=256)
    max_new_tokens: int = Field(default=128, ge=1, le=2048)

    @model_validator(mode="after")
    def _ends_with_the_user(self) -> SteeredChatRequest:
        if self.messages[-1].role != "user":
            raise ValueError("a conversation to reply to ends with the user's turn")
        return self


SetPrompt = Annotated[str, Field(min_length=1, max_length=20_000)]
MAX_SET_PROMPTS = 64
MIN_PROBE_PROMPTS = 4


class SteeringVectorRequest(WireModel):
    """A difference of means between two sets of prompts at one layer.

    Contrastive activation addition: the mean residual stream after
    `layer`, at each prompt's last token, over the positive prompts minus
    the same over the negative ones. Added back in, it pushes the model
    towards whatever separates the two sets.
    """

    model_config = VERBATIM

    label: str = Field(min_length=1, max_length=120)
    layer: int = Field(ge=0)
    positive: list[SetPrompt] = Field(min_length=1, max_length=MAX_SET_PROMPTS)
    negative: list[SetPrompt] = Field(min_length=1, max_length=MAX_SET_PROMPTS)
    chat: bool = True


class SteeringVector(WireModel):
    """A steering vector Lab holds for its owner until the model changes."""

    id: str
    label: str
    layer: int
    norm: float
    positive: int = Field(ge=1)
    negative: int = Field(ge=1)


class ProbeRequest(WireModel):
    """A linear probe trained to tell two sets of prompts apart at one layer.

    Logistic regression on the residual stream after `layer`, at each
    prompt's last token - the same reading a steering vector is made from.
    Each set needs a few prompts, so that some can be held out to measure
    the probe on prompts it was not trained on.
    """

    model_config = VERBATIM

    label: str = Field(min_length=1, max_length=120)
    layer: int = Field(ge=0)
    positive: list[SetPrompt] = Field(min_length=MIN_PROBE_PROMPTS, max_length=MAX_SET_PROMPTS)
    negative: list[SetPrompt] = Field(min_length=MIN_PROBE_PROMPTS, max_length=MAX_SET_PROMPTS)
    chat: bool = True


class Probe(WireModel):
    """A probe Lab holds for its owner until the model changes, with how well it did."""

    id: str
    label: str
    layer: int
    positive: int = Field(ge=1)
    negative: int = Field(ge=1)
    accuracy: float = Field(ge=0, le=1)
    folds: int = Field(ge=2)
    chance: float = Field(ge=0, le=1)
    beats_chance: bool


class TargetChange(WireModel):
    """The watched token at the first answer position, before and after."""

    token: InspectedToken
    baseline_logit: float
    edited_logit: float
    baseline_probability: float
    edited_probability: float


class GenerationEvent(WireModel):
    id: int = Field(ge=0)


class GenerationQueued(GenerationEvent):
    type: Literal["queued"] = "queued"
    ahead: int = Field(ge=1)


class GeneratedToken(GenerationEvent):
    """One token of the baseline or the edited answer, as it is written.

    The baseline is written in full before the edited answer starts.
    """

    type: Literal["token"] = "token"
    run: Literal["baseline", "edited"]
    index: int = Field(ge=0)
    token: InspectedToken


class GenerationCompleted(GenerationEvent):
    model_config = VERBATIM

    type: Literal["completed"] = "completed"
    model: LabModelStatus
    prompt: list[InspectedToken]
    baseline: list[InspectedToken]
    edited: list[InspectedToken]
    diverged_at: int | None = Field(default=None, ge=0)
    target: TargetChange | None = None
    edited_text: str | None = None


class GenerationFailed(GenerationEvent):
    """A terminal failure, as the problem a plain request would have answered."""

    type: Literal["error"] = "error"
    problem: ProblemDetail


GenerationStreamEvent = Annotated[
    GenerationQueued | GeneratedToken | GenerationCompleted | GenerationFailed,
    Field(discriminator="type"),
]
