# Working on Primer

Primer is a self-hosted, multi-user RAG application for students and
researchers. Call it Primer, not a "research assistant". Harville Labs'
org-wide standards
([Harville-Labs/agents](https://github.com/Harville-Labs/agents/blob/main/AGENTS.md))
apply; this file adds Primer's commands, layout, and invariants, and departs
from them only where an ADR in `docs/adr/` says so.

## Commands

Run what your change touched, and all of it before opening a pull request.

```bash
uv sync --all-packages --locked --group tools --group docs  # as CI does
uv run ruff check . && uv run ruff format --check . && uv run ty check
uv run pytest tests -q                      # repo, chart, Compose, security policy
uv run pytest services/<name>/tests -q      # one service; starts postgres, qdrant, neo4j itself
(cd services/lab-graphs && uv run pytest tests -q)  # own lock, own environment (ADR 0009)

cd apps/web && pnpm check && pnpm test      # svelte-check, vitest; run from apps/web
pnpm -w run check                           # Biome, from the repository root
pnpm exec biome check --write apps/web/src  # fixes import order

# Generated. CI regenerates each and fails on any diff.
uv run python scripts/dump_openapi.py       # schemas/
pnpm run generate:api                       # apps/web/src/lib/api/generated
uv run python scripts/generate_diagrams.py  # docs/assets/diagrams
uv run mkdocs build --strict

helm lint deploy/helm/primer
```

The root workspace has Biome and nothing else, so `pnpm exec vitest` there
fails to find the binary.

## Layout

- `packages/`: shared Python (`contracts`, `service`, `storage`,
  `observability`, `anomaly`).
- `services/`: `control-api`, `chat`, `retrieval`, `ingestion`, `lab`, and
  `lab-graphs`, which has its own lock. Each keeps its tests in `tests/`,
  against real PostgreSQL, Qdrant, and Neo4j, with recording fakes for other
  services and models.
- `apps/web`: SvelteKit with Svelte 5 runes. Service clients live in
  `src/lib/server/`.
- `tests/`: policy tests that render the chart and Compose and assert on the
  YAML.
- `deploy/helm/primer`, `deploy/images/Dockerfile.*`, `compose.yaml`.
- `docs/`: the published MkDocs site, decisions in `docs/adr/`.

## Invariants and what enforces them

| Invariant | Enforced by |
|---|---|
| No service runs migrations on startup; the chart's hook does | `tests/repo/test_conventions.py` |
| `LibraryAccess` alone decides library access | `tests/repo/test_conventions.py` |
| Runes only in `.svelte` and `.svelte.ts` files | `tests/repo/test_conventions.py` |
| Python deps in `[dependency-groups]`, built with `uv_build` | `tests/repo/test_conventions.py` |
| Components from `@sivir-ui/svelte`, icons from `@lucide/svelte` | `tests/repo/test_conventions.py` |
| Python 3.13; ty, never mypy or Pyright; `docs/superpowers/` untracked | `tests/repo/test_layout.py` |
| Web types are generated from `schemas/`; identity headers go through `forward.ts` | `tests/repo/test_layout.py`, CI diff |
| The browser never calls a service; only server code does | SvelteKit server-only modules (`$lib/server`, private env) |
| Compose has no authentication; no secrets inlined | `tests/compose/`, `tests/helm/test_chart_credentials.py` |

## Judgment

- **Never mutate an object after it has gone into `$state`.** The proxy
  keeps rendering the value from first read. Write back through the
  container (`items[index] = {...}`). It fails silently and looks like a
  stale cache.
- **Translate a dependency's failure at the boundary that calls it** into
  an error named for what was unreachable, and say whether retrying is
  worth it. Fix the read path and the write path together.
- **Guard against vacuous passes.** Assert a list is non-empty before
  looping over it in a test.
- **No vendor-specific asides** naming the tools that wrote the code.
- **Do not use `git reset --hard`.** Branch and cherry-pick instead.
- Issue priority labels are exactly `priority:high`, `priority:medium`,
  `priority:low`, `priority:future`. Issues carry scope, dependencies,
  acceptance criteria, and verification steps.

## Product

- Libraries are private, and sharing must stay possible: routes pass the
  `LibraryAccess` predicate.
- Answers cite their passages; a user can copy or export them with citations.
- Primer never implements authentication. Generic OIDC through
  `oauth2-proxy` provides it (Authentik is the first tested provider);
  Primer trusts the proxy's headers and the ingress strips inbound copies.
- Any OpenAI-compatible endpoint: vLLM, Ollama, llama.cpp, or a hosted API.
- Use Haystack, Docling, and other established libraries rather than
  hand-rolling. Two deliberate exceptions: Lab's SAE encoder in
  `services/lab/src/primer_lab/saes.py` (sae-lens would add about thirty
  packages for an affine map and a top-k), and Studio's mask brush in
  `apps/web/src/lib/studio/mask.ts` (Konva or Fabric would ship a scene
  graph for a brush, an eraser, and undo).
- Tools are operator-controlled, user-approved, and isolated through
  ephemeral MCP sandbox providers. Never expose the host shell.
- Studio uses an operator-brought backend, OpenAI images or ComfyUI, with
  declared capabilities and operator templates
  ([ADR 0010](docs/adr/0010-studio-image-generation.md)).
- Light and dark reading themes through Sivir's semantic tokens in `app.css`
  ([ADR 0001](docs/adr/0001-reading-themes.md)). The web app is a
  desktop-dense application shell, not a scaled-up mobile column.
