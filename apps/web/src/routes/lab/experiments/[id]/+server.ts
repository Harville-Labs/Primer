import { relay } from "#lib/server/lab.ts";
import type { RequestHandler } from "./$types";

export const GET: RequestHandler = (event) =>
  relay(event, (lab) => lab.experiment(event.params.id));

export const PATCH: RequestHandler = async (event) => {
  const body: unknown = await event.request.json();
  return relay(event, (lab) => lab.renameExperiment(event.params.id, body));
};

export const DELETE: RequestHandler = (event) =>
  relay(event, (lab) => lab.deleteExperiment(event.params.id));
