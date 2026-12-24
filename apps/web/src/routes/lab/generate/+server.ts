import { relayStream } from "#lib/server/lab.ts";
import type { RequestHandler } from "./$types";

export const POST: RequestHandler = async (event) => {
  const body: unknown = await event.request.json();
  return relayStream(event, (lab) => lab.generate(body));
};
