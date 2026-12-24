import { owns } from "#lib/libraries.ts";
import { requireStudio } from "#lib/server/studio.ts";
import type { LayoutServerLoad } from "./$types";

export const load: LayoutServerLoad = async ({ parent }) => {
  const { capabilities, libraries, principal } = await parent();
  requireStudio(capabilities);
  return {
    libraryTargets: capabilities.studio_library_available
      ? libraries.filter((library) => owns(principal, library))
      : [],
  };
};
