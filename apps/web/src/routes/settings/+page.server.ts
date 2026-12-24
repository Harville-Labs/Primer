import { error, fail } from "@sveltejs/kit";
import { ApiError } from "#lib/api/client.ts";
import type { DeploymentStatus, ProviderSummary } from "#lib/api/types.ts";
import { apiFor } from "#lib/server/api.ts";
import { chatFor } from "#lib/server/chat.ts";
import { imageDeclaration } from "#lib/settings/images.ts";
import type { Actions, PageServerLoad } from "./$types";

/**
 * How this deployment is wired, for whoever runs it.
 *
 * Both halves are asked for, because they live in different services and an
 * operator needs them together: Control knows what it is connected to, Chat
 * knows which endpoints can answer a question.
 *
 * Neither is smoothed over on failure. This is the page someone opens when
 * something is already wrong, so a service that will not answer is the most
 * useful thing it can report rather than a reason to show nothing.
 */
export const load: PageServerLoad = async ({ request, fetch, parent }) => {
  const { capabilities } = await parent();
  if (!capabilities.is_admin) {
    error(403, "Changing this deployment is restricted to administrators.");
  }

  const [status, providers] = await Promise.all([
    apiFor(request, fetch)
      .deploymentStatus()
      .catch((): DeploymentStatus | null => null),
    capabilities.chat_available
      ? chatFor(request, fetch)
          .providers()
          .catch((): ProviderSummary[] | null => null)
      : null,
  ]);

  return { status, providers };
};

export const actions: Actions = {
  add: async ({ request, fetch }) => {
    const form = await request.formData();
    const name = String(form.get("name") ?? "").trim();
    const baseUrl = String(form.get("base_url") ?? "").trim();
    if (!name || !baseUrl) {
      return fail(400, { error: "A provider needs a name and a URL." });
    }
    const declared = imageDeclaration(form);
    if (!declared.ok) return fail(400, { error: declared.error });
    const servesChat = form.get("serves_chat") !== "false";
    if (!servesChat && declared.images === null) {
      return fail(400, { error: "A provider that serves no chat needs image models." });
    }
    try {
      await chatFor(request, fetch).addProvider({
        name,
        base_url: baseUrl,
        api_key: String(form.get("api_key") ?? "") || null,
        enabled: true,
        supports_logprobs: form.get("supports_logprobs") === "true",
        supports_prompt_logprobs: form.get("supports_prompt_logprobs") === "true",
        serves_chat: servesChat,
        images: declared.images,
      });
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { added: true };
  },

  toggle: async ({ request, fetch }) => {
    const form = await request.formData();
    try {
      await chatFor(request, fetch).updateProvider(String(form.get("id")), {
        enabled: form.get("enabled") === "true",
      });
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { updated: true };
  },

  declare: async ({ request, fetch }) => {
    const form = await request.formData();
    const flag = String(form.get("flag"));
    if (flag !== "supports_logprobs" && flag !== "supports_prompt_logprobs") {
      return fail(400, { error: `${flag} is not something a provider declares.` });
    }
    try {
      await chatFor(request, fetch).updateProvider(String(form.get("id")), {
        [flag]: form.get("value") === "true",
      });
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { updated: true };
  },

  images: async ({ request, fetch }) => {
    const form = await request.formData();
    const declared =
      form.get("withdraw") === "true"
        ? ({ ok: true, images: null } as const)
        : imageDeclaration(form);
    if (!declared.ok) return fail(400, { error: declared.error });
    if (declared.images === null && form.get("withdraw") !== "true") {
      return fail(400, { error: "Name at least one image model, or withdraw the declaration." });
    }
    try {
      await chatFor(request, fetch).updateProvider(String(form.get("id")), {
        images: declared.images,
      });
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { updated: true };
  },

  remove: async ({ request, fetch }) => {
    const form = await request.formData();
    try {
      await chatFor(request, fetch).removeProvider(String(form.get("id")));
    } catch (cause) {
      if (cause instanceof ApiError) return fail(cause.status, { error: cause.message });
      throw cause;
    }
    return { removed: true };
  },
};
