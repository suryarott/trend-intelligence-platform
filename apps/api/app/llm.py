"""Provider-abstracted LLM layer (§25.4). A thin interface so the
underlying model can be swapped without touching call sites in the
scoring/classification/mapping pipeline (Sections 12-22) — every future
call site depends on LLMClient, never on a concrete provider directly.

Anthropic is the primary provider per the source blueprint, for
classification, attribute extraction, and explanation generation — all
text-in/text-out generation tasks Claude handles directly.

[NEEDS VALIDATION] Anthropic does not offer a native text-embeddings
endpoint as of this writing. embed() below is stubbed against the source
blueprint's assumption that Anthropic covers the whole AI/LLM Layer;
Anthropic's own documentation instead points to Voyage AI for embeddings.
Confirm the actual embedding provider before Sprint 3-6 wires embed() for
real (trend/product vectors feed pgvector similarity search — §12, §17).
Kept behind this same interface either way, so nothing above this layer
needs to know or care which provider produces the vector.

Nothing calls this client yet — every method below is a deliberate
NotImplementedError pointing at the sprint that wires it for real, the
same "fail loudly with a pointer, never fake success" pattern used for
Clerk in app/auth/identity.py.
"""

from __future__ import annotations

import abc

import anthropic

from app.config import settings


class LLMClient(abc.ABC):
    """Everything the pipeline needs from a model provider — embeddings,
    classification, attribute extraction, explanation generation.
    """

    @abc.abstractmethod
    async def embed(self, text: str) -> list[float]:
        """Trend/product text -> vector, for pgvector similarity (§12, §17)."""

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


class AnthropicLLMClient(LLMClient):
    """Primary provider (§25.4). Construction is real (fails loudly without
    a key); every call is a stub pointing at the sprint that wires it.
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

    async def embed(self, text: str) -> list[float]:
        raise NotImplementedError(
            "Anthropic has no native embeddings endpoint as of this writing — "
            "confirm the actual embedding provider (see module docstring) "
            "before Sprint 3-6 wires this for real."
        )

    async def classify(
        self, text: str, taxonomy: list[str], *, multi_label: bool = True, max_labels: int | None = None
    ) -> list[str]:
        raise NotImplementedError("Wired in Sprint 3-4 alongside trend classification (§14).")

    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        raise NotImplementedError("Wired in Sprint 1-2 alongside product catalog ingestion (§17 step 1).")

    async def generate_explanation(self, evidence: dict) -> str:
        raise NotImplementedError("Wired in Sprint 7 alongside the recommendation engine (§22-23).")


_client: LLMClient | None = None


def get_llm_client() -> LLMClient:
    """FastAPI-dependency-friendly accessor. Swap the concrete
    implementation here — or override this in tests — without touching
    any call site.
    """
    global _client
    if _client is None:
        _client = AnthropicLLMClient()
    return _client
