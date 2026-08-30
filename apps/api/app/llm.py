"""Provider-abstracted LLM/embedding layer (§25.4). Two separate
interfaces, not one, because generation and embeddings have unrelated
cost/latency/determinism profiles:

- LLMClient (classify, extract_attributes, generate_explanation) — Anthropic.
  These need real model reasoning; AnthropicLLMClient is the concrete
  implementation.
- EmbeddingClient (embed) — a small local sentence-transformers model,
  not a paid API. Decided over Anthropic/Voyage for three reasons:
  (1) zero marginal cost at any volume, no rate limits to design around;
  (2) determinism — Sprint 5-6's exit criteria requires "fixed inputs
  reproduce identical scores"; a model pinned by revision hash in this repo
  can't silently version-drift the way a hosted embeddings API can;
  (3) it already runs inside the existing Celery worker container
  (app/worker.py), so no new service or external dependency to keep up.

  Model: BAAI/bge-small-en-v1.5 (33M params, 384-dim, MIT license) — chosen
  over the more commonly-reached-for all-MiniLM-L6-v2 because it scores
  meaningfully higher on retrieval/similarity benchmarks at the same size
  and speed, which is exactly what dedup_trends' >=0.90 cosine-similarity
  merge (§13) depends on getting right.

  [IMPORTANT] BGE models are asymmetric: they expect a query-side
  instruction prefix when embedding a *search query*, but NOT when
  embedding the *documents/trends/products* being searched over. Mixing
  this up doesn't error — it just quietly degrades match quality, which is
  exactly the kind of bug that's invisible until dedup starts missing
  merges or trend_product_mapping's >=0.45 threshold starts misbehaving.
  embed_document() and embed_query() are kept as two distinct methods
  (not one embed() with a bool flag) specifically so call sites can't
  forget which one they need.

Sprint 1-2 wired the first AnthropicLLMClient method for real:
extract_attributes(), scoped to category + tags only (see
CATEGORY_TAXONOMY below) — the fuller §17 use_case/material/occasion set
is still deferred. Sprint 3-4 wires the second: classify() (§14), used for
both a trend's trend_type (single-label, TREND_TYPE_TAXONOMY) and its
category (multi-label, the same CATEGORY_TAXONOMY products use — matters
for Sprint 5-6's trend_product_mapping, which relates a trend to a product
partly by category). generate_explanation() is still a deliberate
NotImplementedError stub pointing at Sprint 7, same "fail loudly with a
pointer, never fake success" pattern used for Clerk in
app/auth/identity.py. LocalEmbeddingClient has been real since the
embeddings split, for the same reason: no external credential/validation
gate blocks it the way there is for Clerk and Anthropic.
"""

from __future__ import annotations

import abc

import anthropic
from sentence_transformers import SentenceTransformer

from app.config import settings

_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

# Shared by products (extract_attributes) and trends (classify) so the two
# can be compared directly in Sprint 5-6's trend_product_mapping — aligned
# to the Product Development Document's target-audience product fit (§
# market research). §17's fuller use_case/material/occasion attribute set
# for products is still deferred.
CATEGORY_TAXONOMY = [
    "apparel_gear",
    "wellness",
    "home",
    "beauty_personal_care",
    "food_beverage",
    "accessories",
]

# §14 trend_type taxonomy — the "multi-domain coverage" the source doc's
# positioning calls out explicitly (not limited to social/Gen-Z trends):
# consumer, product, social, cultural, search, commerce, industry signals.
TREND_TYPE_TAXONOMY = [
    "consumer",
    "product",
    "social",
    "cultural",
    "search",
    "commerce",
    "industry_category",
]


class LLMClient(abc.ABC):
    """Everything the pipeline needs from a generative model provider —
    classification, attribute extraction, explanation generation.
    """

    @abc.abstractmethod
    async def classify(
        self, text: str, taxonomy: list[str], *, multi_label: bool = True, max_labels: int | None = None
    ) -> list[str]:
        """Trend type / category classification against a fixed taxonomy (§14)."""

    @abc.abstractmethod
    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        """Product understanding: use_case/material/occasion/etc. (§17 step 1)."""

    @abc.abstractmethod
    async def generate_explanation(self, evidence: dict) -> str:
        """"Why this matched" text, constrained to the structured evidence
        already computed — never an independently asserted new fact (§25.4
        guardrail: reduces hallucination risk, no unexplained claim in the UI).
        """


class EmbeddingClient(abc.ABC):
    """Text -> vector, for pgvector similarity (§12, §17). Split from
    LLMClient — see module docstring for why.
    """

    @abc.abstractmethod
    async def embed_document(self, text: str) -> list[float]:
        """Embed a trend/product/signal being indexed for later search."""

    @abc.abstractmethod
    async def embed_query(self, text: str) -> list[float]:
        """Embed a search query being matched against already-indexed vectors."""


class AnthropicLLMClient(LLMClient):
    """Primary generation provider (§25.4). Construction is real (fails
    loudly without a key); every call is a stub pointing at the sprint
    that wires it.
    """

    def __init__(self, api_key: str | None = None):
        key = api_key or settings.anthropic_api_key
        if not key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set — AnthropicLLMClient cannot be "
                "constructed. Expected in local dev until a key is added to "
                "apps/api/.env; nothing in Sprint 0 calls this client yet."
            )
        self._client = anthropic.AsyncAnthropic(api_key=key)

    async def classify(
        self, text: str, taxonomy: list[str], *, multi_label: bool = True, max_labels: int | None = None
    ) -> list[str]:
        """§14 — used for both trend_type (multi_label=False) and category
        (multi_label=True). Same tool-use pattern as extract_attributes():
        an `enum` on each array item makes an out-of-taxonomy label a
        request-level validation error from Anthropic's side, not a value
        this code has to notice and reject after the fact.
        """
        max_items = max_labels if max_labels is not None else (1 if not multi_label else 3)
        tool = {
            "name": "classification",
            "description": "Best-fit label(s) for this text, drawn only from the given taxonomy.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "labels": {
                        "type": "array",
                        "items": {"type": "string", "enum": taxonomy},
                        "minItems": 1,
                        "maxItems": max_items,
                        "description": "Most relevant label(s) first.",
                    },
                },
                "required": ["labels"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=128,
            tools=[tool],
            tool_choice={"type": "tool", "name": "classification"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"Classify this text against the given taxonomy — choose only from: "
                        f"{', '.join(taxonomy)}.\n\n{text}"
                    ),
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "classification":
                return list(block.input.get("labels", []))[:max_items]
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        """Sprint 1-2 scope: category + tags only, wired for real. Uses
        tool-use to force structured output — a malformed free-text JSON
        parse here would corrupt catalog data silently, which is worse
        than the extraction just failing loudly.
        """
        tool = {
            "name": "product_attributes",
            "description": "Structured category + tags for a catalog product listing.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": CATEGORY_TAXONOMY,
                        "description": "Single best-fit category from the fixed taxonomy.",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": (
                            "Up to 5 short, lowercase descriptive tags (use case, "
                            "material, style) — free text, not from a fixed list."
                        ),
                    },
                },
                "required": ["category", "tags"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=256,
            tools=[tool],
            tool_choice={"type": "tool", "name": "product_attributes"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Extract catalog attributes for this product listing. Only use "
                        "information present in the text — never invent specifics that "
                        "aren't stated.\n\n" + text
                    ),
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "product_attributes":
                result = block.input
                return {"category": [result["category"]], "tags": list(result.get("tags", []))}
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def generate_explanation(self, evidence: dict) -> str:
        raise NotImplementedError("Wired in Sprint 7 alongside the recommendation engine (§22-23).")


class LocalEmbeddingClient(EmbeddingClient):
    """BAAI/bge-small-en-v1.5 via sentence-transformers, run in-process
    in the Celery worker. See module docstring for the query/document
    prefix asymmetry — get this wrong and matches silently degrade rather
    than error, so don't bypass embed_document/embed_query to call the
    model directly elsewhere in the codebase.
    """

    _MODEL_NAME = "BAAI/bge-small-en-v1.5"

    def __init__(self) -> None:
        self._model = SentenceTransformer(self._MODEL_NAME)

    async def embed_document(self, text: str) -> list[float]:
        return self._model.encode(text, normalize_embeddings=True).tolist()

    async def embed_query(self, text: str) -> list[float]:
        return self._model.encode(
            _BGE_QUERY_PREFIX + text, normalize_embeddings=True
        ).tolist()


_client: LLMClient | None = None
_embedding_client: EmbeddingClient | None = None


def get_llm_client() -> LLMClient:
    """FastAPI-dependency-friendly accessor. Swap the concrete
    implementation here — or override this in tests — without touching
    any call site.
    """
    global _client
    if _client is None:
        _client = AnthropicLLMClient()
    return _client


def get_embedding_client() -> EmbeddingClient:
    """FastAPI-dependency-friendly accessor for the embedding side —
    kept separate from get_llm_client() since the two are now unrelated
    providers (see module docstring).
    """
    global _embedding_client
    if _embedding_client is None:
        _embedding_client = LocalEmbeddingClient()
    return _embedding_client
