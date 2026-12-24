import type { LabScoreRequest } from "#lib/api/types.ts";
import { relay } from "#lib/server/lab.ts";
import type { RequestHandler } from "./$types";

export const POST: RequestHandler = async (event) => {
  const body = (await event.request.json()) as LabScoreRequest;
  return relay(event, (lab) => lab.score(body));
};
