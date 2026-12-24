"""Reordering what the vector search found, by reading it properly.

A vector search compares a question to a passage through two embeddings that
were made without knowing about each other. It is fast and it is
approximate, and the approximation shows in the ordering: the passage that
actually answers the question is often in the first twenty results but not
in the first six.

A reranker reads the pair together and scores it. That is far more expensive
per passage, which is the whole design: search widely and cheaply, then read
a shortlist carefully. Fetching twenty and keeping six costs one reranker
pass over twenty short texts and buys an ordering that a vector search
cannot produce at any `top_k`.

Off unless configured. Compose and the chart configure the reranker they
bundle, but either can be turned off, and a deployment without a reranker
endpoint must behave exactly as it did before this existed - the vector
ordering, truncated to what was asked for.

The protocol is a `/rerank` endpoint, which llama.cpp's llama-server (the
one Primer bundles), vLLM, text-embeddings-inference, Cohere and Jina all
serve - though not identically, and the differences are load-bearing.
text-embeddings-inference reads the passages from `texts` and returns
`score`; the others read `documents` and return `relevance_score`. Primer
sends both names and reads either, because an operator may swap the bundled
server for anyone's.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx2
from pydantic import AliasChoices, BaseModel, Field, TypeAdapter

logger = logging.getLogger(__name__)


class _Entry(BaseModel):
    """One passage's result, with its relevance under either server's name.

    `relevance_score` is Cohere's and llama-server's, and `score` is TEI's. Reading only one
    with a default is worse than failing: every passage comes back scored
    zero, the ordering still looks reranked because the indices are
    honoured, and a relevance floor then discards the entire result.
    """

    index: int
    score: float = Field(validation_alias=AliasChoices("relevance_score", "score"))


class _Results(BaseModel):
    results: list[_Entry]


_ANSWER = TypeAdapter(_Results | list[_Entry])


@dataclass(frozen=True)
class Reranked:
    """One passage's place after reading, by its position in the input."""

    index: int
    score: float


class Reranker:
    """Scores question-and-passage pairs against a configured endpoint."""

    def __init__(
        self, base_url: str, model: str, api_key: str | None, timeout_seconds: float
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key
        self._timeout = timeout_seconds

    def rank(self, query: str, passages: list[str], keep: int) -> list[Reranked]:
        """Order these passages by how well they answer the question.

        Returns positions rather than the passages themselves, so the caller
        keeps whatever it had attached to each one - the chunk id, the page,
        the document it came from.
        """
        if not passages:
            return []
        response = httpx2.post(
            f"{self._base_url}/rerank",
            timeout=self._timeout,
            headers={"Authorization": f"Bearer {self._api_key or 'none'}"},
            json={
                "model": self._model,
                "query": query,
                "texts": passages,
                "documents": passages,
                "top_n": keep,
            },
        )
        response.raise_for_status()
        answer = _ANSWER.validate_python(response.json())
        entries = answer.results if isinstance(answer, _Results) else answer
        return [Reranked(index=entry.index, score=entry.score) for entry in entries[:keep]]


def reorder(
    reranker: Reranker | None,
    query: str,
    hits: list,
    text_of,
    keep: int,
) -> list:
    """Rerank if a reranker is configured, and never fail the search over it.

    A reranker that is down is a worse ordering, not a lost answer. The
    vector results are already correct and already the answer Primer would
    have given a moment ago, so a failure here falls back to them rather
    than turning a working search into an error.
    """
    if reranker is None or not hits:
        return hits[:keep]
    try:
        ranked = reranker.rank(query, [text_of(hit) for hit in hits], keep)
    except (httpx2.HTTPError, httpx2.InvalidURL, ValueError):
        logger.warning("reranking failed; falling back to the vector ordering", exc_info=True)
        return hits[:keep]
    if not ranked:
        return hits[:keep]
    kept = []
    for entry in ranked:
        if not 0 <= entry.index < len(hits):
            continue
        hit = hits[entry.index]
        hit.score = entry.score
        kept.append(hit)
    return kept
