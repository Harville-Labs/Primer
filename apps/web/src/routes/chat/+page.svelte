<script lang="ts">
import { Plus } from "@lucide/svelte";
import { Alert, Button, Composer, Conversation, Progress } from "@sivir-ui/svelte";
import { untrack } from "svelte";
import { parseEvents, type StreamState } from "#lib/api/sse.ts";
import type { ConversationSummary, MessageSummary } from "#lib/api/types.ts";
import { ChatUploads } from "#lib/chat-uploads.svelte.ts";
import ChatScope from "#lib/components/ChatScope.svelte";
import ChatTurn from "#lib/components/ChatTurn.svelte";
import CitationPanel from "#lib/components/CitationPanel.svelte";
import ModelPicker from "#lib/components/ModelPicker.svelte";
import UploadNotices from "#lib/components/UploadNotices.svelte";
import { draft } from "#lib/draft.svelte.ts";
import { LibrarySources } from "#lib/library-sources.svelte.ts";
import { modelOf, unqualify } from "#lib/models.ts";
import { Transcript } from "#lib/transcript.svelte.ts";
import { modelChanges } from "#lib/transcript.ts";
import { discardLibrary, uploadDocument } from "#lib/upload-client.ts";
import { afterNavigate, goto, invalidateAll, replaceState } from "$app/navigation";
import { page } from "$app/state";
import type { PageData } from "./$types";

let { data }: { data: PageData } = $props();

let libraryId = $state("");
let model = $state("");
let question = $state("");
let acrossLibrary = $state(false);
const transcript = new Transcript();
let conversationId = $state<string | null>(null);
let streaming = $state(false);
let sourcesOpen = $state(false);
let sourcesFor = $state<StreamState | null>(null);
let revealed = $state<{ position: number; token: number } | null>(null);
let revealToken = 0;
const sources = new LibrarySources();
$effect(() => {
  if (sourcesOpen) sources.load(libraryId);
});

let started = $derived(conversationId !== null);
let dragging = $state(false);
let linkedName = $derived(data.libraries.find((library) => library.id === libraryId)?.name);
let announcement = $state("");
const uploads = new ChatUploads({
  upload: uploadDocument,
  discard: discardLibrary,
  announce: (message) => (announcement = message),
});
let thread = $state(0);

let shown = $state<string | null>(null);

let thinking = $derived(streaming && (transcript.last?.stream.text ?? "") === "");

/**
 * Everything that belongs to the thread on screen, cleared.
 *
 * The library is deliberately not here. Whether it survives depends on
 * how the thread was left, and the two callers disagree: opening
 * another conversation takes that conversation's library, while
 * starting over keeps the one at hand.
 */
function clearThread() {
  shown = null;
  conversationId = null;
  transcript.clear();
  question = "";
  sourcesFor = null;
  sourcesOpen = false;
  revealed = null;
  uploads.clear();
  thread += 1;
}

/**
 * Show a stored conversation, replacing whatever is on screen.
 *
 * The only thing that writes over a transcript, and it is only ever
 * called with one that a load actually returned.
 */
function show(opened: { conversation: ConversationSummary; messages: MessageSummary[] } | null) {
  clearThread();
  libraryId = opened?.conversation.library_id ?? "";
  if (!opened) return;
  shown = opened.conversation.id;
  conversationId = shown;
  transcript.open(opened.messages);
  const answered = modelOf(opened.messages);
  if (answered) model = answered;
}

$effect(() => {
  const opened = data.opened;
  if (!opened) return;
  if (untrack(() => shown) === opened.conversation.id) return;
  untrack(() => show(opened));
});

afterNavigate(({ to }) => {
  if (to?.url.pathname !== "/chat") return;
  if (to.url.searchParams.get("conversation") !== null) return;
  if (untrack(() => shown) === null && untrack(() => transcript.length) === 0) return;
  show(null);
});

let answerable = $derived(data.models.length > 0);

async function accept(files: File[]) {
  libraryId = await uploads.accept(files, {
    libraryId,
    libraryName: linkedName,
    started,
    capabilities: data.capabilities,
  });
  await invalidateAll();
}

async function discard() {
  if (!uploads.offered) return;
  libraryId = "";
  await uploads.discard();
  await invalidateAll();
}

async function ask() {
  const asked = question.trim();
  if (!asked || streaming || !answerable) return;

  question = "";
  streaming = true;
  if (!conversationId) draft.begin(asked);
  announcement = "Waiting for an answer.";
  const answer = transcript.ask(asked);

  try {
    const response = await fetch("/chat/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: asked,
        ...(conversationId ? { conversation_id: conversationId } : {}),
        ...(libraryId ? { library_id: libraryId } : {}),
        ...(libraryId && acrossLibrary ? { breadth: "library" } : {}),
        ...unqualify(model),
      }),
    });
    if (!response.ok || !response.body) throw new Error("The server refused the question.");

    for await (const event of parseEvents(response.body)) answer.apply(event);
    conversationId = answer.stream.conversationId ?? conversationId;
    if (conversationId && shown !== conversationId) {
      shown = conversationId;
      replaceState(`/chat?conversation=${conversationId}`, page.state);
    }
    await invalidateAll();
    draft.settle();
  } catch {
    answer.fail("connection_lost", "The connection closed before the answer finished.");
  } finally {
    streaming = false;
    draft.settle();
    announcement = answer.stream.error ? "The answer stopped early." : "Answer received.";
  }
}

async function startOver() {
  clearThread();
  draft.settle();
  announcement = "Started a new chat.";
  if (page.url.searchParams.has("conversation")) await goto("/chat");
}

let switches = $derived(modelChanges(transcript.turns));

/**
 * Open the sources panel on one answer.
 *
 * A position is passed only when the reader arrived by following a
 * marker. Asking for the sources outright opens the list at the top,
 * because nothing in particular was asked about - and a fresh token
 * every time, so following the same marker twice scrolls back to it
 * rather than doing nothing.
 */
function showSources(stream: StreamState, position: number | null = null) {
  sourcesFor = stream;
  sourcesOpen = true;
  revealed = position === null ? null : { position, token: ++revealToken };
}
</script>

<!--
  The chat fills the height it is given, so the composer sits at the bottom
  of the frame rather than under the conversation wherever that happens to
  end.
-->
<div class="flex h-full min-h-0 flex-col">
  <!--
	  A header for the thread, above the thread. What answers a question is
	  the model, and which model that is was previously never on screen at
	  all - the picker hid itself whenever a deployment served only one, so
	  the common case showed nothing. It is stated here whether or not there
	  is a choice to make, because "which model wrote this" is a question
	  about the answer in front of you rather than a setting.
	-->
  <header class="shrink-0 border-b border-border pb-2">
    <div class="mx-auto flex w-full max-w-3xl items-center justify-between gap-3">
      <ModelPicker models={data.models} problem={data.modelsProblem} bind:value={model} />

      <!--
			  The way back to a blank page, and the only way to change the
			  library a conversation is answered from. Absent until there is
			  something to leave behind.
			-->
      {#if transcript.length > 0}
        <Button size="sm" variant="ghost" onclick={startOver} disabled={streaming}>
          <Plus size={14} aria-hidden="true" />
          New chat
        </Button>
      {/if}
    </div>

    <!--
		  A question can sit unanswered for a long time on a small model, and
		  until now nothing on the page moved while it did: the composer went
		  quiet and the conversation simply stopped, which reads as a request
		  that was dropped rather than one being worked on. The bar runs from
		  asking until the first token arrives, and then hands over to the
		  text, which is a better progress indicator than any bar.

		  It keeps its height when idle so the header does not jump by a
		  pixel and a half every time a question is asked.
		-->
    <div class="mx-auto mt-2 h-[3px] w-full max-w-3xl">
      {#if thinking}
        <Progress indeterminate class="h-[3px]" />
      {/if}
    </div>
  </header>

  {#if data.modelsProblem}
    <!--
		  On the page, not in a toast. A deployment with no model stays broken
		  until someone changes something, and a message that fades after five
		  seconds is one nobody who arrives later ever sees. It names the
		  endpoint, because the person reading this is usually the person who
		  has to go and fix it.
		-->
    <Alert.Root variant="error" class="mx-auto mt-4 w-full max-w-3xl">
      <Alert.Title>No model can answer questions</Alert.Title>
      <Alert.Description>{data.modelsProblem}</Alert.Description>
    </Alert.Root>
  {/if}

  {#if data.unopened}
    <!--
		  Said out loud. A thread that simply appeared blank would look like a
		  conversation that lost its messages, which is a much worse thing to
		  believe than either of these.
		-->
    <Alert.Root variant={data.unopened === "missing" ? "warning" : "error"} class="mt-4">
      <Alert.Description>
        {data.unopened === "missing"
          ? "That conversation is no longer here. This is a new one."
          : "That conversation could not be opened. It is still stored; try again in a moment."}
      </Alert.Description>
    </Alert.Root>
  {/if}

  <!--
  Constrained here rather than in the frame. Answers are prose, and prose set
  the full width of a desktop window is unreadable - but the frame around it
  holds tables that need every pixel.
-->
  <!--
  The whole conversation is the drop target, not a separate upload control.
  Dropping a file into a chat is how people expect to add something to what
  they are talking about, and a dropzone beside it would be a second place to
  do the same thing.
-->
  <div
    class="relative mx-auto mt-6 flex min-h-0 w-full max-w-3xl flex-1 flex-col"
    ondragover={(event) => {
      event.preventDefault();
      dragging = true;
    }}
    ondragleave={(event) => {
      // Only when the pointer leaves the region itself: moving between
      // children fires dragleave constantly and would flicker the overlay.
      if (!event.currentTarget.contains(event.relatedTarget as Node)) dragging = false;
    }}
    ondrop={(event) => {
      event.preventDefault();
      dragging = false;
      void accept([...(event.dataTransfer?.files ?? [])]);
    }}
    role="presentation"
  >
    {#if dragging}
      <!--
		  Named rather than a bare highlight, because where the file lands is
		  the thing in question: an existing library, or a new one.
		-->
      <div
        class="pointer-events-none absolute inset-0 z-20 flex items-center justify-center
				rounded-lg border-2 border-dashed border-primary bg-background/85 text-sm font-medium"
      >
        {linkedName ? `Add to ${linkedName}` : "Drop to start a library from this file"}
      </div>
    {/if}

    <Conversation.Root class="flex-1">
      <!--
		  The transcript is what a reader scrolls, so it keeps the gesture:
		  reaching the top or the bottom stops there rather than passing it
		  outward. On a phone that was the difference between scrolling the
		  conversation and dragging the whole interface around behind it.
		-->
      <Conversation.Content class="overscroll-contain">
        {#if transcript.length === 0}
          <Conversation.Empty>
            {#if libraryId}
              Ask a question about this library. Every answer cites the passages it used.
            {:else}
              Ask anything. Link a library below to have answers drawn from your own documents and
              cited.
            {/if}
          </Conversation.Empty>
        {/if}

        {#key thread}
          {#each transcript.turns as turn, index (index)}
            <ChatTurn {turn} switchedTo={switches[index]} onshowsources={showSources} />
          {/each}
        {/key}
      </Conversation.Content>
      <Conversation.ScrollButton />
    </Conversation.Root>

    <Composer.Root
      bind:value={question}
      disabled={!answerable || streaming}
      onSubmit={ask}
      class="mt-4"
    >
      <Composer.Input
        placeholder={!answerable
          ? "No model is available to answer."
          : libraryId
          ? "Ask about this library…"
          : "Ask anything…"}
        aria-label="Your question"
      />
      <Composer.Toolbar>
        <Composer.Actions></Composer.Actions>
        <Composer.Submit />
      </Composer.Toolbar>
    </Composer.Root>

    <ChatScope
      libraries={data.libraries}
      bind:libraryId
      bind:acrossLibrary
      locked={started}
      pending={uploads.pending}
    />

    <!--
	  Uploads happen without the user reading this corner of the page, so they
	  are announced politely rather than left to be noticed.
	-->
    <p class="sr-only" aria-live="polite">{announcement}</p>

    <UploadNotices {uploads} ondiscard={discard} />
  </div>
</div>

{#if sourcesFor}
  <CitationPanel
    citations={sourcesFor.citations}
    documents={sources.byId}
    bind:open={sourcesOpen}
    reveal={revealed}
  />
{/if}
