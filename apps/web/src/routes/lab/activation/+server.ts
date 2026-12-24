import { relay } from "#lib/server/lab.ts";
import type { RequestHandler } from "./$types";

export const POST: RequestHandler = async (event) => {
  const body: unknown = await event.request.json();
  return relay(event, (lab) => lab.activation(body));
};
