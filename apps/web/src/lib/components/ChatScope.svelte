<script lang="ts">
import { Library } from "@lucide/svelte";
import { Attachment, Toggle } from "@sivir-ui/svelte";
import type { LibrarySummary } from "#lib/api/types.ts";
import type { ChatUploads } from "#lib/chat-uploads.svelte.ts";
import LibraryLink from "#lib/components/LibraryLink.svelte";

let {
  libraries,
  libraryId = $bindable(""),
  acrossLibrary = $bindable(false),
  locked,
  pending,
}: {
  libraries: LibrarySummary[];
  libraryId?: string;
  acrossLibrary?: boolean;
  locked: boolean;
  pending: ChatUploads["pending"];
} = $props();
</script>

<div class="mt-2 flex flex-wrap items-center justify-between gap-3">
  <div class="flex flex-wrap items-center gap-2">
    <LibraryLink {libraries} bind:value={libraryId} {locked} />
    {#if libraryId}
      <Toggle
        bind:pressed={acrossLibrary}
        size="sm"
        variant="outlined"
        title="Answer from passages across the whole library, not only the nearest ones"
      >
        <Library class="size-4" aria-hidden="true" />
        Across the library
      </Toggle>
    {/if}
    {#each pending as upload (upload.id)}
      <Attachment.Item
        file={upload.file}
        status={upload.status}
        removable={false}
        class="max-w-[14rem]"
      />
    {/each}
  </div>

  {#if !libraryId}
    <p class="mr-12 text-xs text-muted-foreground sm:mr-0">Answers will not be cited.</p>
  {/if}
</div>
