# Working on Primer

Check: `xfmt . && uv run pytest && pnpm test`. xfmt lints, formats and runs every
type check. Sync first with `uv sync --all-packages --locked --group tools` and
`pnpm install`. The graph builder's tests run on their own:
`cd services/lab-graphs && uv run pytest tests`.

Layout:
- `packages/`: shared Python libraries.
- `services/`: control-api, chat, retrieval, ingestion, lab; each has `src/` and `tests/`.
- `apps/web`: the SvelteKit app.
- `tests/`: repository, chart, and Compose policy tests.
- `deploy/`: Helm chart and Dockerfiles. `docs/`: the MkDocs site.
