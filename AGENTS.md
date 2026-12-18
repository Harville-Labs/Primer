# Working on Primer

Check: `uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest`,
then `cd apps/web && pnpm check && pnpm test`. Sync first with
`uv sync --all-packages --locked --group tools`.

Layout:
- `packages/`: shared Python libraries.
- `services/`: control-api, chat, retrieval, ingestion, lab; each has `src/` and `tests/`.
- `apps/web`: the SvelteKit app.
- `tests/`: repository, chart, and Compose policy tests.
- `deploy/`: Helm chart and Dockerfiles. `docs/`: the MkDocs site.
