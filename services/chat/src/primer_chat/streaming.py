"""Turning a question into a stream of events.

The order of operations is the security property. Authorization happens
first and the answer is never begun without it, so an unauthorized question
reaches neither Retrieval nor a model. Citations are emitted before any text,
because they are known before any text exists - they come from what was
retrieved, not from what is written.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass
from uuid import UUID

import anyio
from haystack.dataclasses import ToolCall as ModelToolCall
from primer_contracts.chat import (
    CitationEvent,
    MessageCompleted,
    MessageDelta,
    MessageRole,
    MessageStarted,
    MessageState,
    ReasoningDelta,
    StreamError,
)
from primer_contracts.identity import Principal
from primer_contracts.indexing import Breadth, SearchRequest
from sqlalchemy.ext.asyncio import AsyncSession

from primer_chat.budget import estimate_tokens, passages_that_fit, split_history
from primer_chat.clients import (
    LibraryAuthority,
    LibraryForbidden,
    PassageSource,
    SearchFailed,
)
from primer_chat.compaction import Compactor
from primer_chat.config import Settings
from primer_chat.failures import describe, is_endpoint_failure
from primer_chat.generation import ChatGenerator, Endpoint, ToolExchange
from primer_chat.interruption import Event, Relayed, abandon
from primer_chat.models import Conversation
from primer_chat.rag import (
    NO_CONTEXT_REPLY,
    SUMMARY_PREAMBLE,
    SYSTEM_PROMPT,
    UNGROUNDED_SYSTEM_PROMPT,
    build_context,
    build_prompt,
    with_summary,
    with_tools,
)
from primer_chat.reasoning import Channel
from primer_chat.repository import ChatRepository, summarize_message
from primer_chat.tool_turn import MAX_TOOL_ROUNDS, ToolDesk

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Answering:
    """Everything one turn needs, resolved before any of it begins."""

    principal: Principal
    conversation: Conversation
    question: str
    model: str | None = None
    endpoint: Endpoint | None = None
    provider_id: UUID | None = None
    breadth: Breadth = "focused"


class Responder:
    """Runs one turn and yields the events it produces."""

    def __init__(
        self,
        settings: Settings,
        control: LibraryAuthority,
        retrieval: PassageSource,
        generator: ChatGenerator,
        tools: ToolDesk | None = None,
    ) -> None:
        self._settings = settings
        self._control = control
        self._retrieval = retrieval
        self._generator = generator
        self._tools = tools
        self._compactor = Compactor(settings, generator)

    @property
    def _characters_per_token(self) -> float:
        return self._settings.chat_characters_per_token

    def _window(self, turn: Answering) -> int:
        """The model's context, less the room the answer itself needs."""
        return self._settings.context_tokens(turn.model) - self._settings.chat_reply_tokens

    def _summary_allowance(self, turn: Answering) -> int:
        """The most a summary may cost.

        Never more than a quarter of the window, however large the setting
        is. A summary is a convenience; the passages this question is
        answered from are the point, and a small model must not spend half
        its context remembering a conversation it can no longer ground.
        """
        return min(self._settings.chat_summary_tokens, max(0, self._window(turn) // 4))

    def _summary_room(self, turn: Answering, summary: str | None) -> int:
        """Room set aside for what is remembered of the compacted turns.

        A fixed reservation rather than the length of the summary that
        happens to exist, because compaction runs inside the turn and the
        summary it writes is longer than the one it replaces. Reserving what
        a summary is allowed to grow to keeps the arithmetic true whether or
        not this turn is the one that compacts.
        """
        if self._settings.chat_compact_history:
            reserved = self._summary_allowance(turn)
        elif summary:
            reserved = estimate_tokens(summary, characters_per_token=self._characters_per_token)
        else:
            return 0
        return reserved + estimate_tokens(
            SUMMARY_PREAMBLE, characters_per_token=self._characters_per_token
        )

    def _room_for_passages(self, turn: Answering, system_prompt: str, summary_room: int) -> int:
        """What the passages may cost, before any history is considered.

        Measured against a prompt with no passages in it, so the question and
        the scaffolding around it are paid for first. History is fitted
        afterwards into whatever the passages leave.
        """
        empty = build_prompt(turn.question, build_context(()))
        return (
            self._window(turn)
            - summary_room
            - estimate_tokens(system_prompt, characters_per_token=self._characters_per_token)
            - estimate_tokens(empty, characters_per_token=self._characters_per_token)
        )

    async def respond(self, session: AsyncSession, turn: Answering) -> AsyncIterator[Event]:
        """Answer one question, emitting events as the answer takes shape.

        If the reader leaves partway, what they were sent is stored as a
        failed answer rather than left STREAMING. See `interruption`.
        """
        relayed = Relayed()
        try:
            async with aclosing(self._turn(session, turn)) as events:
                async for event in events:
                    relayed.note(event)
                    yield event
        except (anyio.get_cancelled_exc_class(), GeneratorExit):
            with anyio.CancelScope(shield=True):
                await abandon(session, relayed)
            raise

    async def _turn(self, session: AsyncSession, turn: Answering) -> AsyncGenerator[Event]:
        repository = ChatRepository(session)
        conversation = turn.conversation
        event_id = 0

        history = await repository.history_for(
            conversation.id,
            limit=self._settings.chat_history_messages,
            after_ordinal=conversation.summary_through_ordinal,
        )
        summary = conversation.summary
        summary_room = self._summary_room(turn, summary)

        def next_id() -> int:
            nonlocal event_id
            current = event_id
            event_id += 1
            return current

        await repository.add_message(
            conversation,
            role=MessageRole.USER,
            state=MessageState.COMPLETED,
            content=turn.question,
        )
        message = await repository.add_message(
            conversation,
            role=MessageRole.ASSISTANT,
            state=MessageState.STREAMING,
            provider_model=turn.model or getattr(self._generator, "model", None),
            provider_id=turn.provider_id,
        )
        await session.commit()

        yield MessageStarted(id=next_id(), message_id=message.id, conversation_id=conversation.id)

        grounded = conversation.library_id is not None
        offered = await self._tools.offered(turn.principal) if self._tools else ()
        system_prompt = with_tools(
            SYSTEM_PROMPT if grounded else UNGROUNDED_SYSTEM_PROMPT, enabled=bool(offered)
        )
        context = build_context(())

        if grounded:
            try:
                scope = await self._control.library_scope(turn.principal, conversation.library_id)
            except LibraryForbidden:
                await repository.finish_message(
                    message,
                    state=MessageState.FAILED,
                    content="",
                    error_code="library_unavailable",
                )
                await session.commit()
                yield StreamError(
                    id=next_id(),
                    code="library_unavailable",
                    detail="That library is no longer available to you.",
                )
                return

            chunks = ()
            if scope.generation_ids:
                try:
                    result = await self._retrieval.search(SearchRequest(
                        principal=turn.principal,
                        library_id=conversation.library_id,
                        generation_ids=scope.generation_ids,
                        query=turn.question,
                        limit=self._settings.retrieval_limit,
                        breadth=turn.breadth,
                    ))
                except SearchFailed as failed:
                    await repository.finish_message(
                        message,
                        state=MessageState.FAILED,
                        content="",
                        error_code=failed.code,
                    )
                    await session.commit()
                    yield StreamError(id=next_id(), code=failed.code, detail=str(failed))
                    return
                chunks = result.chunks

            retrieved = build_context(chunks)

            if retrieved.is_empty:
                completed = await repository.finish_message(
                    message, state=MessageState.COMPLETED, content=NO_CONTEXT_REPLY
                )
                await session.commit()
                yield MessageDelta(id=next_id(), text=NO_CONTEXT_REPLY)
                yield MessageCompleted(id=next_id(), message=summarize_message(completed))
                return

            context = retrieved.head(passages_that_fit(
                retrieved,
                budget=self._room_for_passages(turn, system_prompt, summary_room),
                characters_per_token=self._settings.chat_characters_per_token,
            ))

            if context.is_empty:
                await repository.finish_message(
                    message,
                    state=MessageState.FAILED,
                    content="",
                    error_code="context_exhausted",
                )
                await session.commit()
                yield StreamError(
                    id=next_id(),
                    code="context_exhausted",
                    detail=(
                        "This question leaves no room for the passages found for it. "
                        "Ask something shorter, or choose a model with a larger context."
                    ),
                )
                return

            for index, citation in enumerate(context.citations, start=1):
                yield CitationEvent(id=next_id(), index=index, citation=citation)

        prompt = build_prompt(turn.question, context) if grounded else turn.question

        dropped, history = split_history(
            history,
            budget=self._window(turn)
            - summary_room
            - estimate_tokens(system_prompt, characters_per_token=self._characters_per_token)
            - estimate_tokens(prompt, characters_per_token=self._characters_per_token),
            characters_per_token=self._characters_per_token,
        )

        if dropped and self._settings.chat_compact_history:
            written = await self._compactor.compact(
                summary,
                dropped,
                budget=self._summary_allowance(turn),
                model=turn.model,
            )
            if written:
                summary = written
                await repository.set_summary(
                    conversation, summary=summary, through_ordinal=dropped[-1].ordinal
                )
                await session.commit()

        system_prompt = with_summary(system_prompt, summary)

        text = ""
        thinking: str | None = None
        exchanges: tuple[ToolExchange, ...] = ()
        try:
            for round_ in range(MAX_TOOL_ROUNDS + 1):
                calls: list[ModelToolCall] = []
                async for fragment in self._generator.stream(
                    system_prompt,
                    prompt,
                    history=history,
                    model=turn.model,
                    endpoint=turn.endpoint,
                    tools=offered if round_ < MAX_TOOL_ROUNDS else (),
                    exchanges=exchanges,
                ):
                    if isinstance(fragment, ModelToolCall):
                        calls.append(fragment)
                    elif fragment.channel is Channel.REASONING:
                        thinking = (thinking or "") + fragment.text
                        yield ReasoningDelta(id=next_id(), text=fragment.text)
                    else:
                        text += fragment.text
                        yield MessageDelta(id=next_id(), text=fragment.text)
                if not calls or self._tools is None:
                    break
                async for event in self._tools.handle_all(
                    session,
                    principal=turn.principal,
                    conversation_id=conversation.id,
                    calls=calls,
                    next_id=next_id,
                ):
                    if isinstance(event, ToolExchange):
                        exchanges = (*exchanges, event)
                    else:
                        yield event
        except Exception as error:
            code, detail = describe(error)
            logger.exception("message %s: generation failed (%s)", message.id, code)

            await repository.finish_message(
                message,
                state=MessageState.FAILED,
                content=text,
                reasoning=thinking,
                citations=context.citations,
                error_code=code,
            )
            await session.commit()
            yield StreamError(id=next_id(), code=code, detail=detail)
            if not is_endpoint_failure(error):
                raise
            return

        completed = await repository.finish_message(
            message,
            state=MessageState.COMPLETED,
            content=text,
            reasoning=thinking,
            citations=context.citations,
        )
        await session.commit()
        yield MessageCompleted(
            id=next_id(), message=summarize_message(completed, context.citations)
        )
