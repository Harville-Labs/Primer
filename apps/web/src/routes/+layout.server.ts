import type { ConversationSummary } from "#lib/api/types.ts";
import { apiFor } from "#lib/server/api.ts";
import { chatFor } from "#lib/server/chat.ts";
import type { LayoutServerLoad } from "./$types";

export const load: LayoutServerLoad = async ({ request, fetch }) => {
  const api = apiFor(request, fetch);
  const [capabilities, libraries, principal] = await Promise.all([
    api.capabilities(),
    api.libraries(),
    api.me().catch(() => null),
  ]);

  const conversations: ConversationSummary[] = capabilities.chat_available
    ? await chatFor(request, fetch)
        .conversations()
        .catch(() => [])
    : [];

  return { capabilities, libraries, principal, conversations };
};
