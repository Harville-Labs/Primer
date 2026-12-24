"""Fitting a prompt into the window the model actually has.

Two facts shape this. A context window is finite and differs per model, and
Primer cannot measure a prompt against one: it talks to any
OpenAI-compatible endpoint, so the tokenizer belongs to a model it has never
heard of. Downloading one would be a network call in an air-gapped
deployment and still wrong for half the models people run.

So this estimates, conservatively, and the estimate is tuned by
configuration rather than pretending to be exact. Overflowing is the failure
worth avoiding: a prompt one token too long is refused by the endpoint after
the user has waited, while a prompt that leaves a few hundred tokens unused
costs nothing anyone can see.

What gets cut, and in what order, is the part that matters. The passages
retrieved for this question go in first: an answer that cites the user's
documents is what a library is for, and one written without them is a
different kind of answer wearing the same clothes. The earlier turns go in
second, newest first, because a conversation is understood from its end.

Deciding what to cut is all this module does. What happens to the turns on
the way out - summarized into the conversation's running memory, or simply
forgotten - is `compaction.py`, which is why the split is returned whole
rather than only the half that stays.
"""

from __future__ import annotations

import math

from primer_contracts.chat import MessageRole

from primer_chat.rag import GroundedContext, HistoryTurn

CHARACTERS_PER_TOKEN = 4.0

MESSAGE_OVERHEAD_TOKENS = 8


def estimate_tokens(text: str, *, characters_per_token: float = CHARACTERS_PER_TOKEN) -> int:
    """What one message is likely to cost, rounded up."""
    return MESSAGE_OVERHEAD_TOKENS + math.ceil(len(text) / characters_per_token)


def passages_that_fit(
    context: GroundedContext,
    *,
    budget: int,
    characters_per_token: float = CHARACTERS_PER_TOKEN,
) -> int:
    """How many passages fit, counting from the best-scoring one.

    A prefix rather than a subset: the passages are numbered in the prompt
    and the citations are parallel to them, so keeping the first `n` is the
    only way to drop any without renumbering what the model was shown.
    """
    spent = 0
    for count, passage in enumerate(context.passages):
        spent += estimate_tokens(passage, characters_per_token=characters_per_token)
        if spent > budget:
            return count
    return len(context.passages)


def split_history(
    history: tuple[HistoryTurn, ...],
    *,
    budget: int,
    characters_per_token: float = CHARACTERS_PER_TOKEN,
) -> tuple[tuple[HistoryTurn, ...], tuple[HistoryTurn, ...]]:
    """The turns that do not fit and the turns that do, in that order.

    Both halves are returned because both are wanted: the recent turns are
    replayed, and the older ones are what compaction is given to summarize.
    They partition the history, so nothing is quietly in neither.
    """
    kept: list[HistoryTurn] = []
    remaining = budget
    for turn in reversed(history):
        cost = estimate_tokens(turn.content, characters_per_token=characters_per_token)
        if cost > remaining:
            break
        remaining -= cost
        kept.append(turn)
    kept.reverse()

    while kept and kept[0].role is MessageRole.ASSISTANT:
        kept.pop(0)

    return history[: len(history) - len(kept)], tuple(kept)


def history_that_fits(
    history: tuple[HistoryTurn, ...],
    *,
    budget: int,
    characters_per_token: float = CHARACTERS_PER_TOKEN,
) -> tuple[HistoryTurn, ...]:
    """The most recent turns that fit, oldest dropped first."""
    _, kept = split_history(history, budget=budget, characters_per_token=characters_per_token)
    return kept


def truncate_to_tokens(
    text: str, *, budget: int, characters_per_token: float = CHARACTERS_PER_TOKEN
) -> str:
    """Cut text down to an estimated token count, at a word boundary.

    For text that came back from a model that was asked to be brief and was
    not. The budget it was given is what the rest of the prompt was measured
    against, so it is enforced here rather than hoped for.
    """
    limit = max(0, int((budget - MESSAGE_OVERHEAD_TOKENS) * characters_per_token))
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip()
    return f"{cut}…" if cut else ""
