import { studioRelay } from "#lib/server/studio.ts";
import type { RequestHandler } from "./$types";

/**
 * Add a copy of an image to a library. Control validates the id and
 * decides whether the caller may change that library, as it does for an
 * upload; this only carries the request there.
 */
export const POST: RequestHandler = async (event) => {
  const body: unknown = await event.request.json();
  return studioRelay(event, (control) =>
    control.addStudioImageToLibrary(event.params.imageId, body),
  );
};
