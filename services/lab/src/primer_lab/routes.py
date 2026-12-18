"""Lab's status, choosing its model, and inspecting a prompt.

Also the helpers every run shares - finding the resident model, reading a
prompt, and queueing the work - which the editing routes call too.
"""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Request, status
from primer_contracts.errors import ErrorCode
from primer_contracts.lab import (
    ActivationRequest,
    ActivationVector,
    ChatTurn,
    InspectRequest,
    InspectResponse,
    PromptInput,
)
from primer_contracts.lab_status import LabStatus, LoadModelRequest
from primer_service.errors import ProblemError

from primer_lab.config import Settings
from primer_lab.host import ModelHost, Resident, SwitchInProgress
from primer_lab.identity import CurrentPrincipal, can_choose_model
from primer_lab.inspection import (
    Prompt,
    has_chat_template,
    inspect_prompt,
    read_activation,
    render_conversation,
    tokenize,
)
from primer_lab.queue import PositionCallback, QueueFull, RunQueue, RunTimedOut
from primer_lab.sources import ModelUnavailable

router = APIRouter(prefix="/api/v1/lab", tags=["lab"])


def _status(request: Request, allowed: bool) -> LabStatus:
    settings: Settings = request.app.state.settings
    host: ModelHost = request.app.state.host
    queue: RunQueue = request.app.state.queue
    return LabStatus(
        ready=host.resident is not None,
        model=host.resident.status() if host.resident else None,
        switch=host.switch,
        can_choose_model=allowed,
        max_model_bytes=settings.lab_max_model_bytes,
        queue_depth=queue.depth,
        max_prompt_tokens=settings.lab_max_prompt_tokens,
        max_new_tokens=settings.lab_max_new_tokens,
        graph_max_prompt_tokens=(
            settings.lab_graph_max_prompt_tokens if settings.lab_graph_python else None
        ),
        experiment_retention_days=(
            settings.lab_experiment_retention_days
            if request.app.state.database is not None
            else None
        ),
    )


@router.get("/status", summary="The resident model and any switch in progress")
async def lab_status(request: Request, principal: CurrentPrincipal) -> LabStatus:
    return _status(request, can_choose_model(request.app.state.settings, principal))


@router.put(
    "/model",
    summary="Switch the resident model",
    status_code=status.HTTP_202_ACCEPTED,
    description=(
        "Starts fetching and loading the named model, and answers once that has started. "
        "The switch replaces the model for every user of this Lab; poll the status to see "
        "it finish. Naming the model already resident, or already being switched to, "
        "changes nothing."
    ),
)
async def choose_model(
    request: Request, body: LoadModelRequest, principal: CurrentPrincipal
) -> LabStatus:
    settings: Settings = request.app.state.settings
    if not can_choose_model(settings, principal):
        raise ProblemError(
            code=ErrorCode.IDENTITY_INVALID,
            title="Not allowed to change the model",
            status_code=status.HTTP_403_FORBIDDEN,
            detail="On this deployment the model Lab loads is chosen by "
            + ("administrators." if settings.lab_model_choice == "admins" else "the operator."),
        )
    host: ModelHost = request.app.state.host
    try:
        host.request(body.model)
    except SwitchInProgress:
        raise ProblemError(
            code=ErrorCode.CONFLICT,
            title="Another model is being loaded",
            status_code=status.HTTP_409_CONFLICT,
            detail="Wait for the switch in progress to finish, then try again.",
        ) from None
    except ModelUnavailable as error:
        raise ProblemError(
            code=ErrorCode.VALIDATION_FAILED,
            title="That model cannot be used",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from None
    return _status(request, True)


class ModelChanged(RuntimeError):
    """The resident model was replaced while a run waited for its turn."""


def current_resident(request: Request) -> Resident:
    host: ModelHost = request.app.state.host
    if host.resident is None:
        raise ProblemError(
            code=ErrorCode.CONFLICT,
            title="No model is loaded",
            status_code=status.HTTP_409_CONFLICT,
            detail="Lab is loading a model, or the last load failed. Try again once its "
            "status says it is ready, or choose another model.",
        )
    return host.resident


def read_prompt(request: Request, resident: Resident, body: PromptInput) -> Prompt:
    prompt = tokenize(resident.loaded.model.tokenizer, body.prompt, chat=body.chat)
    return _within_limit(request, prompt, "The prompt is too long")


def read_conversation(request: Request, resident: Resident, messages: list[ChatTurn]) -> Prompt:
    """Render a conversation through the chat template, refusing one the model cannot hold.

    A base model is refused rather than read as plain text, as a prompt
    would be: without a template there is nothing to mark whose turn is
    whose, and its "reply" would be a continuation of the user's words.
    """
    tokenizer = resident.loaded.model.tokenizer
    if not has_chat_template(tokenizer):
        raise refused(
            "This model cannot chat",
            "It has no chat template, so it has no way to tell its turns from yours. Load an "
            "instruction-tuned model, or compare edits on a prompt instead.",
        )
    turns = [turn.model_dump(include={"role", "content"}) for turn in messages]
    return _within_limit(
        request, render_conversation(tokenizer, turns), "The conversation is too long"
    )


def _within_limit(request: Request, prompt: Prompt, title: str) -> Prompt:
    """Checked before queueing, so a prompt that is too long never waits to be refused."""
    settings: Settings = request.app.state.settings
    if len(prompt.ids) > settings.lab_max_prompt_tokens:
        raise refused(
            title,
            f"It is {len(prompt.ids)} tokens"
            + (" with the chat template" if prompt.chat_template else "")
            + f", and this Lab reads at most {settings.lab_max_prompt_tokens} "
            "(PRIMER_LAB_MAX_PROMPT_TOKENS).",
        )
    return prompt


def read_prompt_set(
    request: Request, resident: Resident, prompts: list[str], *, chat: bool
) -> list[list[int]]:
    """Tokenize each of a set of prompts a vector or a probe is made from."""
    return [
        read_prompt(request, resident, PromptInput(prompt=text, chat=chat)).ids for text in prompts
    ]


def check_layer(resident: Resident, layer: int) -> None:
    if layer >= resident.loaded.num_layers:
        raise refused(
            "No such layer",
            f"This model's layers are 0 to {resident.loaded.num_layers - 1}.",
        )


def check_new_tokens(settings: Settings, wanted: int) -> None:
    if wanted > settings.lab_max_new_tokens:
        raise refused(
            "Too many new tokens",
            f"This Lab generates at most {settings.lab_max_new_tokens} "
            "(PRIMER_LAB_MAX_NEW_TOKENS).",
        )


def refused(title: str, detail: str) -> ProblemError:
    return ProblemError(
        code=ErrorCode.VALIDATION_FAILED,
        title=title,
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=detail,
    )


async def run_queued[T](
    request: Request,
    resident: Resident,
    work: Callable[[], T],
    *,
    on_position: PositionCallback | None = None,
    limit_seconds: float | None = None,
    limit_setting: str = "PRIMER_LAB_RUN_TIMEOUT_SECONDS",
) -> T:
    """Run `work` on the queue against `resident`, with every failure named.

    A run is held to `lab_run_timeout_seconds` unless it names its own
    limit, and the setting that limit comes from, so a timeout tells the
    operator which one to raise.
    """
    settings: Settings = request.app.state.settings
    host: ModelHost = request.app.state.host
    queue: RunQueue = request.app.state.queue

    def guarded() -> T:
        # A switch loads through this same queue, so by the time this run
        # starts the model it was tokenized for may have gone. Running it
        # anyway would read token ids through a different vocabulary.
        if host.resident is not resident:
            raise ModelChanged
        return work()

    try:
        return await queue.run(
            guarded,
            limit_seconds=limit_seconds or settings.lab_run_timeout_seconds,
            on_position=on_position,
        )
    except ModelChanged:
        raise ProblemError(
            code=ErrorCode.CONFLICT,
            title="The model changed",
            status_code=status.HTTP_409_CONFLICT,
            detail="Someone switched Lab to another model while this run waited. Run it again "
            "to read it on the new one.",
        ) from None
    except QueueFull as error:
        raise ProblemError(
            code=ErrorCode.QUOTA_EXCEEDED,
            title="Lab is busy",
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"{error.waiting} runs are already waiting. Try again shortly.",
        ) from None
    except RunTimedOut as error:
        raise ProblemError(
            code=ErrorCode.QUOTA_EXCEEDED,
            title="The run took too long",
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"It ran past {error.seconds:.0f}s ({limit_setting}) and was abandoned. A "
            "shorter prompt runs faster; trying again will not.",
        ) from None


@router.post(
    "/inspect",
    summary="Read the logit lens, top MLP neurons and SAE features for a prompt",
    description=(
        "Runs the prompt through the resident model once and returns, for every layer and "
        "position, the residual stream's norm, the logit lens's likeliest tokens, and the "
        "MLP neurons with the largest activations, and the strongest SAE features at layers "
        "this deployment has SAEs for. Summaries, not raw activations: read "
        "one whole vector with the activation route."
    ),
)
async def inspect(
    request: Request, body: InspectRequest, principal: CurrentPrincipal
) -> InspectResponse:
    resident = current_resident(request)
    prompt = read_prompt(request, resident, body)
    model = resident.loaded.model
    reading = await run_queued(
        request,
        resident,
        lambda: inspect_prompt(
            model, prompt, neurons=body.neurons, features=body.features, saes=resident.ready_saes
        ),
    )
    return InspectResponse(
        model=resident.status(),
        chat_template=prompt.chat_template,
        tokens=reading.tokens,
        vocabulary=reading.vocabulary,
        hidden_size=resident.loaded.text_config.hidden_size,
        mlp_width=resident.loaded.text_config.intermediate_size,
        layers=reading.layers,
    )


@router.post(
    "/activation",
    summary="Read one whole activation vector",
    description=(
        "The full vector at one site, layer and position of a prompt. A POST rather than a "
        "GET so the prompt travels in the body, not in a URL that proxies and logs keep."
    ),
)
async def activation(
    request: Request, body: ActivationRequest, principal: CurrentPrincipal
) -> ActivationVector:
    resident = current_resident(request)
    prompt = read_prompt(request, resident, body)
    for name, value, bound in (
        ("layer", body.layer, resident.loaded.num_layers),
        ("token", body.token, len(prompt.ids)),
    ):
        if value >= bound:
            raise refused(
                f"No such {name}", f"The {name} must be below {bound} for this model and prompt."
            )
    if body.site == "attn_out" and (reason := resident.loaded.without_attention(body.layer)):
        raise refused("No attention at that layer", reason)
    model = resident.loaded.model
    values = await run_queued(
        request,
        resident,
        lambda: read_activation(model, prompt, layer=body.layer, token=body.token, site=body.site),
    )
    return ActivationVector(
        model=resident.status(),
        layer=body.layer,
        token=body.token,
        site=body.site,
        values=values,
    )
