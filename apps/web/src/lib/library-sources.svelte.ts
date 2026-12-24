import { readBody } from "#lib/api/body.ts";
import type { DocumentSummary } from "#lib/api/types.ts";

/**
 * The documents a conversation's citations point into, by id.
 *
 * A citation carries ids and an excerpt, not a filename or a media type:
 * those belong to the document, which can be renamed or replaced after
 * the answer was written. So the panel asks for them when it opens, and an
 * image's citation can show the image.
 */
export class LibrarySources {
  byId = $state.raw(new Map<string, DocumentSummary>());
  private wanted = "";
  private readonly fetch: typeof globalThis.fetch;

  constructor(fetch?: typeof globalThis.fetch) {
    this.fetch = fetch ?? globalThis.fetch.bind(globalThis);
  }

  async load(libraryId: string): Promise<void> {
    this.wanted = libraryId;
    if (!libraryId) {
      this.byId = new Map();
      return;
    }
    let documents: DocumentSummary[];
    try {
      const response = await this.fetch(`/libraries/${libraryId}/documents`);
      if (!response.ok) return;
      documents = await readBody<DocumentSummary[]>(response);
    } catch {
      return;
    }
    if (this.wanted !== libraryId) return;
    this.byId = new Map(documents.map((document) => [document.id, document]));
  }
}
