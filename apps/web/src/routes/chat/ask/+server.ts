import { forwardingIdentity } from "#lib/server/forward.ts";
import { eventStream } from "#lib/server/stream.ts";
import { PRIMER_CHAT_URL } from "$app/env/private";
import type { RequestHandler } from "./$types";

/**
 * Proxies the chat stream from the browser to the Chat service.
 *
 * The request body is read here, because which endpoint a question belongs
 * to depends on what is in it. The response is piped through untouched: a
 * stream collected here would arrive all at once, which defeats the point of
 * streaming it.
 */

/** Matched before the id is put in a path, so nothing else can be. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export const POST: RequestHandler = async ({ request, fetch: serverFetch }) => {
  const fetch = forwardingIdentity(request, serverFetch);
  const headers = { "Content-Type": "application/json" };

  const { conversation_id: conversationId, ...body } = (await request.json()) as {
    conversation_id?: string;
  } & Record<string, unknown>;

  if (conversationId !== undefined && !UUID.test(conversationId)) {
    return new Response('{"detail":"That is not a conversation id."}', {
      status: 400,
      headers: { "Content-Type": "application/json" },
    });
  }

  const base = PRIMER_CHAT_URL;
  const { library_id: _library, ...turn } = body;
  const upstream = conversationId
    ? await fetch(`${base}/api/v1/conversations/${conversationId}/messages`, {
        method: "POST",
        headers,
        body: JSON.stringify(turn),
      })
    : await fetch(`${base}/api/v1/conversations`, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
      });

  if (!upstream.ok) {
    return new Response(upstream.body, {
      status: upstream.status,
      headers: { "Content-Type": upstream.headers.get("content-type") ?? "application/json" },
    });
  }

  return eventStream(upstream.body);
};
