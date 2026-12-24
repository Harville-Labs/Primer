/**
 * Uploading from the browser.
 *
 * Everything goes through this server rather than to Control directly. The
 * identity headers Primer trusts are set by the edge proxy in front of it,
 * and a browser that could call Control itself could set them itself and be
 * anyone.
 */

import { readBody } from "#lib/api/body.ts";
import type { DocumentSummary } from "#lib/api/types.ts";
import { encodeFilename, UPLOAD_FILENAME_HEADER } from "#lib/upload.ts";

export interface UploadResult {
  libraryId: string;
  /** Set only when a library was created to hold this file. */
  libraryName: string | null;
  created: boolean;
  document: DocumentSummary;
}

async function failureFrom(response: Response, fallback: string): Promise<Error> {
  try {
    const body = await readBody<{ error?: string }>(response);
    return new Error(body.error ?? fallback);
  } catch {
    return new Error(`${fallback} (${response.status})`);
  }
}

/**
 * Send one file. Without a library, one is created to hold it and named
 * after the file, and `created` says so — which is what lets a caller offer
 * to undo it.
 */
export async function uploadDocument(file: File, libraryId?: string): Promise<UploadResult> {
  const body = new FormData();
  body.append("file", file);
  const query = libraryId ? `?${new URLSearchParams({ libraryId })}` : "";
  const response = await fetch(`/documents${query}`, {
    method: "POST",
    body,
    headers: { [UPLOAD_FILENAME_HEADER]: encodeFilename(file.name) },
  });
  if (!response.ok) {
    throw await failureFrom(response, `${file.name} could not be uploaded.`);
  }
  return await readBody<UploadResult>(response);
}

/** Throw away a library that was created only to hold a dropped file. */
export async function discardLibrary(libraryId: string): Promise<void> {
  const response = await fetch(`/libraries/${libraryId}/discard`, { method: "POST" });
  if (!response.ok) {
    throw await failureFrom(response, "That library could not be removed.");
  }
}
