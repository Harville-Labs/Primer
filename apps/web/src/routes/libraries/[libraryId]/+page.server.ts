import { error, fail } from "@sveltejs/kit";
import { ApiError } from "#lib/api/client.ts";
import type { GraphReading } from "#lib/graph-status.ts";
import { owns } from "#lib/libraries.ts";
import { apiFor } from "#lib/server/api.ts";
import { chatFor } from "#lib/server/chat.ts";
import type { Actions, PageServerLoad } from "./$types";

/**
 * The library's graph coverage, or what stopped it being read.
 *
 * Not awaited by the load: SvelteKit streams it, so the document list is
 * on screen while Retrieval counts the graph and groups it into topics,
 * which on a large library takes noticeably longer than listing documents.
 */
async function readGraph(
  chat: ReturnType<typeof chatFor>,
  libraryId: string,
): Promise<GraphReading> {
  try {
    return { status: await chat.graphStatus(libraryId) };
  } catch (cause) {
    if (cause instanceof ApiError) return { error: cause.message };
    throw cause;
  }
}

export const load: PageServerLoad = async ({ params, parent, request, fetch }) => {
  const api = apiFor(request, fetch);
  const graph = readGraph(chatFor(request, fetch), params.libraryId);
  try {
    const [{ libraries, principal }, documents] = await Promise.all([
      parent(),
      api.documents(params.libraryId),
    ]);
    const library = libraries.find((candidate) => candidate.id === params.libraryId);
    if (!library) error(404, "Library not found");

    const owned = owns(principal, library);
    return {
      library,
      documents,
      graph,
      owned,
      shares: owned ? await api.shares(params.libraryId) : [],
    };
  } catch (cause) {
    if (cause instanceof ApiError) error(cause.status, cause.message);
    throw cause;
  }
};

export const actions: Actions = {
  reindex: async ({ params, request, fetch }) => {
    const form = await request.formData();
    try {
      await apiFor(request, fetch).reindex(params.libraryId, String(form.get("id")));
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { reindexed: true };
  },

  reindexAll: async ({ params, request, fetch }) => {
    try {
      const summary = await apiFor(request, fetch).reindexLibrary(params.libraryId);
      return { rebuilt: summary };
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
  },

  delete: async ({ params, request, fetch }) => {
    const form = await request.formData();
    try {
      await apiFor(request, fetch).deleteDocument(params.libraryId, String(form.get("id")));
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { deleted: true };
  },

  share: async ({ params, request, fetch }) => {
    const form = await request.formData();
    const email = String(form.get("email") ?? "").trim();
    if (!email) return fail(422, { shareError: "Enter the address to share with." });
    try {
      await apiFor(request, fetch).shareLibrary(params.libraryId, email);
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { shareError: cause.message });
      throw cause;
    }
    return { shared: email };
  },

  revoke: async ({ params, request, fetch }) => {
    const form = await request.formData();
    try {
      await apiFor(request, fetch).revokeShare(params.libraryId, String(form.get("userId")));
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { shareError: cause.message });
      throw cause;
    }
    return { revoked: true };
  },
};
