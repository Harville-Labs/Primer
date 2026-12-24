import { createParser } from "eventsource-parser";
import type { Citation, MessageSummary, ToolCallSummary } from "./types";

/**
 * Reading Primer's event stream.
 *
 * Only known event types are acted on. An unrecognised one is skipped rather
 * than guessed at: a future server that adds an event must not make an older
 * browser render something it does not understand.
 */

export interface StreamState {
  messageId: string | null;
  conversationId: string | null;
  /** Accumulated text, in arrival order. */
  text: string;
  /**
   * What the model worked through, for one that thinks aloud.
   *
   * Null until a reasoning event arrives, so a model that does not think
   * aloud is distinguishable from one that does and has not started. The
   * interface shows nothing at all for the former.
   */
  reasoning: string | null;
  citations: Citation[];
  /**
   * Tool calls the model asked for during this answer, in the order it
   * asked. The stream waits on each one until the user decides, so a call
   * in the `requested` phase is a question put to the reader.
   */
  tools: ToolCallSummary[];
  message: MessageSummary | null;
  error: { code: string; detail: string | null } | null;
  /** The highest event id seen, for resuming. */
  lastEventId: number;
  done: boolean;
}

export function emptyStream(): StreamState {
  return {
    messageId: null,
    conversationId: null,
    text: "",
    reasoning: null,
    citations: [],
    tools: [],
    message: null,
    error: null,
    lastEventId: -1,
    done: false,
  };
}

export interface RawEvent {
  type?: string;
  id?: number;
  [key: string]: unknown;
}

/**
 * Fold one event into the running state.
 *
 * Out-of-order and repeated events are dropped by id. A reconnect replays
 * from a point the client already saw, and applying those deltas twice
 * would duplicate text in the middle of an answer.
 */
export function reduce(state: StreamState, event: RawEvent): StreamState {
  const id = typeof event.id === "number" ? event.id : -1;
  if (id <= state.lastEventId) return state;
  const next: StreamState = { ...state, lastEventId: id };

  switch (event.type) {
    case "message.started":
      next.messageId = String(event.message_id);
      next.conversationId = String(event.conversation_id);
      return next;
    case "message.delta":
      next.text = state.text + String(event.text ?? "");
      return next;
    case "reasoning.delta":
      next.reasoning = (state.reasoning ?? "") + String(event.text ?? "");
      return next;
    case "citation":
      next.citations = [...state.citations, event.citation as Citation];
      return next;
    case "message.completed":
      next.message = event.message as MessageSummary;
      next.text = next.message.content;
      next.reasoning = next.message.reasoning ?? next.reasoning;
      next.citations = next.message.citations;
      next.done = true;
      return next;
    case "error":
      next.error = { code: String(event.code), detail: (event.detail as string) ?? null };
      next.done = true;
      return next;
    case "tool.requested":
    case "tool.decided":
    case "tool.completed":
      next.tools = withCall(state.tools, event.call as ToolCallSummary);
      return next;
    case "tool.running":
      next.tools = patchCall(state.tools, String(event.call_id), { phase: "running" });
      return next;
    case "tool.output":
      next.tools = patchCall(state.tools, String(event.call_id), (call) => ({
        output: (call.output ?? "") + String(event.text ?? ""),
      }));
      return next;
    case "heartbeat":
      return next;
    default:
      return next;
  }
}

/**
 * The calls with this one in place of its earlier self, or added at the end.
 *
 * Replaced by id rather than appended, because a call's later events carry
 * the whole call again and the newest copy is the true one.
 */
function withCall(calls: ToolCallSummary[], call: ToolCallSummary): ToolCallSummary[] {
  const index = calls.findIndex((known) => known.id === call.id);
  if (index === -1) return [...calls, call];
  return calls.map((known, at) => (at === index ? call : known));
}

/** The calls with fields changed on one, as a new object so `$state` sees it. */
function patchCall(
  calls: ToolCallSummary[],
  id: string,
  change: Partial<ToolCallSummary> | ((call: ToolCallSummary) => Partial<ToolCallSummary>),
): ToolCallSummary[] {
  return calls.map((call) =>
    call.id === id ? { ...call, ...(typeof change === "function" ? change(call) : change) } : call,
  );
}

/**
 * Split an SSE byte stream into events.
 *
 * The framing is `eventsource-parser`'s rather than ours. What we had
 * handled the shape our own server happens to send and only that: a frame
 * separator of exactly `\n\n`, and a `data:` prefix with exactly one space
 * after the colon. Both are narrower than the specification. The space is
 * optional, so a compliant `data:{"id":1}` was **silently dropped** - no
 * error, just an event that never arrived - and a `\r\n\r\n` separator is
 * not found by a search for `\n\n` at all, so a stream using it would
 * hang rather than yield.
 *
 * Nothing was broken in practice, because Primer's own `sse.py` writes the
 * one shape the old parser understood. That is the problem with it: it
 * worked by agreement with a single sender rather than by following the
 * protocol, and anything between the two - an edge proxy, a future
 * endpoint - only had to be correct to break it.
 */
export async function* parseEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<RawEvent> {
  const ready: RawEvent[] = [];
  const parser = createParser({
    onEvent: (message) => {
      const event = decode(message.data);
      if (event) ready.push(event);
    },
    onError: () => {},
  });

  const reader = body.getReader();
  const decoder = new TextDecoder();
  while (true) {
    const { done, value } = await reader.read();
    if (done) return;
    parser.feed(decoder.decode(value, { stream: true }));
    while (ready.length > 0) yield ready.shift() as RawEvent;
  }
}

/**
 * One event's JSON payload, or null when it is not usable.
 *
 * Primer puts everything in `data` as JSON, including the id it dedupes on
 * - the SSE `id:` field carries the same number, but as text, and reading
 * one of the two rather than both keeps a single source of truth.
 */
function decode(data: string): RawEvent | null {
  if (!data) return null;
  try {
    const event: unknown = JSON.parse(data);
    return isRawEvent(event) ? event : null;
  } catch {
    return null;
  }
}

function isRawEvent(event: unknown): event is RawEvent {
  return typeof event === "object" && event !== null && !Array.isArray(event);
}
