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
is still deferred. Sprint 3-4 wires the second and third: classify() (§14)
— multi-label for BOTH a trend's trend_type and its category (spec is
explicit: trend_type is "not exclusive of Gen Z but not limited to it",
i.e. multi-select, same as category) — and canonicalize() (§13 step 1),
which normalizes a cluster's representative text into a clean title
("run clubs"/"running clubs" -> "Run Club Culture") before it becomes a
Trend's name.

classify() returns a ClassificationResult (labels + confidence), not a
bare list — §14 calls for "confidence_of_classification = softmax_top_score;
if < 0.55, route_to_admin_review_queue". Anthropic's tool-use API doesn't
expose token-level probabilities for structured output the way a
traditional softmax classifier would, so confidence here is
self-reported: the model states its own confidence as a field in the same
tool call. A pragmatic substitute for the spec'd number, not the same
measurement — documented as such wherever it's consumed
(app/tasks/detection.py).

Sprint 7 wires the last two methods: generate_explanation() (§22/§25.4) —
returns an ExplanationText, not a bare string, since only a third of
§22's mandatory explanation object is actually LLM-authored prose (see
its own docstring) — and infer_audience_description()/score_novelty()
were already wired in Sprint 5-6. LocalEmbeddingClient has been real
since the embeddings split, for the same reason every other real method
here is real: no external credential/validation gate blocks it the way
there is for Clerk and Anthropic.
"""

from __future__ import annotations

import abc
import json
from typing import NamedTuple

import anthropic
import groq
from sentence_transformers import SentenceTransformer

from app.config import settings

_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

# Shared by products (extract_attributes) and trends (classify) so the two
# can be compared directly in Sprint 5-6's trend_product_mapping — the
# exact list §14 assumes ("[ASSUMPTION] initial taxonomy"), not something
# guessed independently.
CATEGORY_TAXONOMY = [
    "apparel",
    "footwear",
    "fitness_wellness",
    "beauty_personal_care",
    "home",
    "food_beverage",
    "accessories",
    "outdoor",
    "tech_accessories",
    "other",
]


class ClassificationResult(NamedTuple):
    labels: list[str]
    confidence: float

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

# §19's price_position_fit / §16's ClientGraph price_position — same
# vocabulary the Org Setup screen already uses (apps/web), reused here
# rather than inventing a second one.
PRICE_BAND_TAXONOMY = ["budget", "mid", "premium", "luxury"]

# §19's geography_fit needs a trend-side geography to compare against the
# client's. Single-item taxonomy on purpose: the product doc's own MVP
# assumption is US-only, geography=US (§12 edge cases) — this is real
# infrastructure ready for multi-market expansion, not a workaround, but
# with only one possible label it will always resolve to ["US"] until
# that assumption changes.
GEOGRAPHY_TAXONOMY = ["US"]

# §18's commercial_intent — classified per raw_signal, cached on the row
# (see app/tasks/relevance.py) since it never changes for a given signal.
PURCHASE_INTENT_TAXONOMY = ["purchase_intent", "informational"]

# §20's saturation_penalty proxy — same per-signal cached pattern as
# PURCHASE_INTENT_TAXONOMY above, classified by app/tasks/opportunity.py.
BRAND_LAUNCH_TAXONOMY = ["brand_launch", "not_brand_launch"]


class ExplanationText(NamedTuple):
    why_matched: str
    risks: list[str]
    suggested_next_step: str


class LLMClient(abc.ABC):
    """Everything the pipeline needs from a generative model provider —
    classification, attribute extraction, explanation generation.
    """

    @abc.abstractmethod
    async def classify(
        self, text: str, taxonomy: list[str], *, multi_label: bool = True, max_labels: int | None = None
    ) -> ClassificationResult:
        """Trend type / category classification against a fixed taxonomy (§14)."""

    @abc.abstractmethod
    async def canonicalize(self, text: str) -> str:
        """Normalize a trend's representative text into a clean canonical
        title (§13 step 1) — e.g. "run clubs"/"running clubs"/"run club
        culture" -> "Run Club Culture". The caller (detect_trends) is
        responsible for recording the pre-canonicalization text as a
        TrendAlias; this method only produces the title.
        """

    @abc.abstractmethod
    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        """Product understanding: use_case/material/occasion/etc. (§17 step 1)."""

    @abc.abstractmethod
    async def infer_audience_description(self, text: str) -> str:
        """§19's audience_overlap needs a trend-side audience to compare
        against the client's (business_profiles.audience_description) —
        this generates that description in the same voice/shape as a
        business profile's own field, so the two embeddings are actually
        comparable, not describing different kinds of things. The caller
        (app/tasks/relevance.py) embeds the result; this method only
        produces the text.
        """

    @abc.abstractmethod
    async def score_novelty(self, text: str) -> float:
        """§18's novelty input — 0 (a mature, long-established market norm)
        to 1 (genuinely new). Self-reported, same reasoning as
        classify()'s confidence field: there's no ground truth "concept
        age" oracle to compute this from, so this asks the model directly
        rather than leaving the input unimplemented.
        """

    @abc.abstractmethod
    async def generate_explanation(self, evidence: dict) -> ExplanationText:
        """§22's mandatory explanation object — but only the LLM-authored
        third of it. why_matched/risks/suggested_next_step are prose;
        evidence_links, affected_products, lifecycle, and confidence are
        structured data the caller (app/tasks/opportunity.py) already
        computed and assembles around this result, not something this
        method invents. Constrained to the structured evidence dict
        passed in — never an independently asserted new fact (§25.4
        guardrail: reduces hallucination risk, no unexplained claim in
        the UI).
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
    ) -> ClassificationResult:
        """§14 — used for both trend_type and category, both multi-label
        per spec. Same tool-use pattern as extract_attributes(): an `enum`
        on each array item makes an out-of-taxonomy label a request-level
        validation error from Anthropic's side, not a value this code has
        to notice and reject after the fact.

        `confidence` is self-reported (see module docstring on why this
        isn't a true softmax score) — asked for in the same tool call so
        the model commits to it alongside the labels, not as an
        afterthought in a separate call.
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
                    "confidence": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 1,
                        "description": "Your confidence that these are the correct label(s), 0-1.",
                    },
                },
                "required": ["labels", "confidence"],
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
                labels = list(block.input.get("labels", []))[:max_items]
                confidence = float(block.input.get("confidence", 0.0))
                return ClassificationResult(labels=labels, confidence=confidence)
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def canonicalize(self, text: str) -> str:
        """§13 step 1. Tool-use with a single required string field, same
        "structured output, not free text" reasoning as everywhere else in
        this file — a bare text completion here risks the model adding
        commentary around the title instead of just the title.
        """
        tool = {
            "name": "canonical_title",
            "description": "A clean, canonical title for this trend concept.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": (
                            "Title Case, concise (under ~6 words), naming the underlying "
                            "concept rather than repeating the input verbatim — e.g. "
                            "'run clubs' / 'running clubs' -> 'Run Club Culture'."
                        ),
                    },
                },
                "required": ["title"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=64,
            tools=[tool],
            tool_choice={"type": "tool", "name": "canonical_title"},
            messages=[
                {
                    "role": "user",
                    "content": f"Give this trend a clean canonical title:\n\n{text}",
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "canonical_title":
                title = block.input.get("title")
                if title:
                    return title
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        """Sprint 1-2 wired category + tags; Sprint 5-6 adds §17 step 1's
        full structured set — use_case[]/material[]/occasion[]/
        target_activity[]/style_tags[] — needed for real now that
        trend_product_mapping's attribute_overlap (§17 step 2) reads
        result["use_case"] on both sides of the comparison. `tags` is kept
        alongside these, not replaced by them: it's the freeform display
        field the Sprint 1-2 catalog UI already renders, while the five
        structured lists are what backend matching logic reads. Called
        against trend text too (app/tasks/relevance.py) — material/
        occasion/etc. just come back empty for a trend, which is fine;
        only use_case is read on that side.

        Tool-use to force structured output — a malformed free-text JSON
        parse here would corrupt catalog data silently, which is worse
        than the extraction just failing loudly.
        """
        tool = {
            "name": "product_attributes",
            "description": "Structured attributes for a catalog product listing or trend description.",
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
                            "Up to 5 short, lowercase descriptive tags, freeform — "
                            "not from a fixed list, for display only."
                        ),
                    },
                    "use_case": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": "What this is used for/during, e.g. 'post-workout recovery'.",
                    },
                    "material": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": "Materials mentioned or clearly implied, e.g. 'EVA foam'. Empty if none.",
                    },
                    "occasion": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": "Occasions/contexts this fits, e.g. 'loungewear'. Empty if none.",
                    },
                    "target_activity": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": "Activities this is aimed at, e.g. 'running'. Empty if none.",
                    },
                    "style_tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 5,
                        "description": "Style/aesthetic descriptors, e.g. 'athletic', 'minimalist'. Empty if none.",
                    },
                },
                "required": ["category", "tags", "use_case", "material", "occasion", "target_activity", "style_tags"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=512,
            tools=[tool],
            tool_choice={"type": "tool", "name": "product_attributes"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Extract structured attributes for this product or trend description. Only "
                        "use information present in the text — never invent specifics that aren't "
                        "stated; leave a field as an empty array if the text doesn't support it.\n\n"
                        + text
                    ),
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "product_attributes":
                result = block.input
                return {
                    "category": [result["category"]],
                    "tags": list(result.get("tags", [])),
                    "use_case": list(result.get("use_case", [])),
                    "material": list(result.get("material", [])),
                    "occasion": list(result.get("occasion", [])),
                    "target_activity": list(result.get("target_activity", [])),
                    "style_tags": list(result.get("style_tags", [])),
                }
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def infer_audience_description(self, text: str) -> str:
        """§19 — a short audience description for a trend, written in the
        same shape as business_profiles.audience_description (e.g.
        "Active-lifestyle consumers, 25-40, US") so the two are actually
        comparable once embedded, not just both "some text about people."
        """
        tool = {
            "name": "audience_description",
            "description": "A short description of who is engaging with this trend.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "description": {
                        "type": "string",
                        "description": (
                            "One sentence, e.g. 'Active-lifestyle consumers, 25-40, US' — "
                            "demographic/psychographic terms, not a restatement of the trend itself."
                        ),
                    },
                },
                "required": ["description"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=128,
            tools=[tool],
            tool_choice={"type": "tool", "name": "audience_description"},
            messages=[
                {
                    "role": "user",
                    "content": f"Who is the likely audience engaging with this trend?\n\n{text}",
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "audience_description":
                description = block.input.get("description")
                if description:
                    return description
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def score_novelty(self, text: str) -> float:
        """§18 — see the abstract method's docstring on why this is
        self-reported rather than computed from any ground truth.
        """
        tool = {
            "name": "novelty_score",
            "description": "How novel this concept is as a market trend, not as a lifelong existing norm.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "novelty": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": 1,
                        "description": (
                            "0 = this describes a long-established, mature market category or behavior "
                            "(e.g. 'jeans', 'coffee'). 1 = a genuinely new concept that didn't exist as a "
                            "distinct trend a year or two ago."
                        ),
                    },
                },
                "required": ["novelty"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=64,
            tools=[tool],
            tool_choice={"type": "tool", "name": "novelty_score"},
            messages=[{"role": "user", "content": f"Rate how novel this trend concept is:\n\n{text}"}],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "novelty_score":
                return float(block.input.get("novelty", 0.0))
        raise RuntimeError("Anthropic response did not include the expected tool_use block")

    async def generate_explanation(self, evidence: dict) -> ExplanationText:
        """§22/§25.4 — evidence-constrained by construction, not just by
        instruction: the prompt below serializes `evidence` as the ONLY
        source of fact the model is given, and explicitly tells it not to
        introduce anything beyond it. `evidence` is expected to carry
        exactly what's needed to explain the match: trend name/category,
        the action decided, the affected product(s), and a handful of
        representative signal excerpts — never raw internals like
        embeddings or every signal in the cluster.
        """
        tool = {
            "name": "explanation",
            "description": "Why this trend matched this client, constrained strictly to the given evidence.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "why_matched": {
                        "type": "string",
                        "description": (
                            "1-2 sentences on why this trend is relevant, citing only the given evidence "
                            "(e.g. which signals/sources, which product it fits)."
                        ),
                    },
                    "risks": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": 3,
                        "description": "Concrete caveats a reader should weigh before acting, grounded in the evidence.",
                    },
                    "suggested_next_step": {
                        "type": "string",
                        "description": "One concrete, actionable next step appropriate to the decided action.",
                    },
                },
                "required": ["why_matched", "risks", "suggested_next_step"],
            },
        }
        response = await self._client.messages.create(
            model=settings.anthropic_model,
            max_tokens=384,
            tools=[tool],
            tool_choice={"type": "tool", "name": "explanation"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Explain this trend recommendation using ONLY the facts in the evidence below — "
                        "never state a fact, statistic, or claim that isn't directly supported by it.\n\n"
                        f"Evidence:\n{evidence}"
                    ),
                }
            ],
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == "explanation":
                result = block.input
                return ExplanationText(
                    why_matched=result.get("why_matched", ""),
                    risks=list(result.get("risks", [])),
                    suggested_next_step=result.get("suggested_next_step", ""),
                )
        raise RuntimeError("Anthropic response did not include the expected tool_use block")


class GroqLLMClient(LLMClient):
    """Alternate LLMClient (see get_llm_client() below) — hosted
    open-weight models via Groq's OpenAI-style tool-calling API, selected
    with LLM_PROVIDER=groq. Every method mirrors AnthropicLLMClient's
    exact tool schema and prompt text one-for-one, so switching provider
    changes who answers each question, not what's being asked.

    Open-weight models are measurably weaker than Claude at staying
    strictly inside a JSON-schema `enum` constraint — classify() and
    extract_attributes() add a defensive post-filter no Anthropic method
    needs, dropping/rejecting a label the model returned that isn't
    actually in the taxonomy rather than trusting the schema alone to
    have enforced it server-side.
    """

    def __init__(self, api_key: str | None = None):
        key = api_key or settings.groq_api_key
        if not key:
            raise RuntimeError(
                "LLM_PROVIDER=groq but GROQ_API_KEY is not set — get one free at "
                "https://console.groq.com/keys."
            )
        self._client = groq.AsyncGroq(api_key=key)

    # gpt-oss (and reasoning models generally) spend tokens on internal
    # "thinking" before emitting the actual tool call, unlike Claude's
    # tool-use — each call site's max_tokens below was sized only for the
    # expected OUTPUT (e.g. canonicalize's 64, sized for a ~6-word title),
    # which starved the reasoning pass and produced "Tool choice is
    # required, but model did not call a tool" on every short-output
    # method (canonicalize/score_novelty/infer_audience_description) even
    # though longer-output methods (classify/extract_attributes) happened
    # to have enough headroom by coincidence. Found live (2026-09-20)
    # testing against a real Groq account. Clamped once here rather than
    # raising every call site's own number, so the literal values passed
    # in still document "how much actual output text is expected".
    _MIN_REASONING_TOKENS = 600

    async def _tool_call(self, name: str, description: str, parameters: dict, prompt: str, max_tokens: int) -> dict:
        messages = [{"role": "user", "content": prompt}]
        for attempt in range(2):
            try:
                response = await self._client.chat.completions.create(
                    model=settings.groq_model,
                    max_tokens=max(max_tokens, self._MIN_REASONING_TOKENS),
                    tools=[{"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}],
                    tool_choice={"type": "function", "function": {"name": name}},
                    messages=messages,
                )
            except groq.BadRequestError as exc:
                # Found live (2026-09-20): for longer, more open-ended
                # prompts (generate_explanation, given several products +
                # signals), gpt-oss sometimes drafts a full prose answer
                # instead of calling the forced tool at all — Groq surfaces
                # this as a 400 with code "tool_use_failed" and the
                # drafted prose in `failed_generation`, regardless of how
                # much max_tokens headroom it's given (confirmed: retried
                # the same prompt at 1500 tokens, got the same failure at
                # the same cutoff point — this is the model ignoring
                # tool_choice, not running out of room). One retry with an
                # explicit system-level instruction reinforcing tool-only
                # output resolves it in practice; if it fails twice, the
                # existing call sites already catch and degrade to their
                # own fallback (e.g. opportunity.py's templated
                # explanation), so this isn't a hard failure either way.
                body = getattr(exc, "body", None) or {}
                if attempt == 0 and isinstance(body, dict) and body.get("error", {}).get("code") == "tool_use_failed":
                    messages = [
                        {
                            "role": "system",
                            "content": (
                                f"You must respond ONLY by calling the '{name}' function with valid arguments. "
                                "Do not write any prose, explanation, or commentary outside the function call."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ]
                    continue
                raise
            tool_calls = response.choices[0].message.tool_calls
            if tool_calls:
                break
        else:
            raise RuntimeError(f"Groq response did not include the expected '{name}' tool call")
        return json.loads(tool_calls[0].function.arguments)

    async def classify(
        self, text: str, taxonomy: list[str], *, multi_label: bool = True, max_labels: int | None = None
    ) -> ClassificationResult:
        max_items = max_labels if max_labels is not None else (1 if not multi_label else 3)
        result = await self._tool_call(
            "classification",
            "Best-fit label(s) for this text, drawn only from the given taxonomy.",
            {
                "type": "object",
                "properties": {
                    "labels": {
                        "type": "array",
                        "items": {"type": "string", "enum": taxonomy},
                        "minItems": 1,
                        "maxItems": max_items,
                        "description": "Most relevant label(s) first.",
                    },
                    "confidence": {
                        "type": "number", "minimum": 0, "maximum": 1,
                        "description": "Your confidence that these are the correct label(s), 0-1.",
                    },
                },
                "required": ["labels", "confidence"],
            },
            f"Classify this text against the given taxonomy — choose only from: {', '.join(taxonomy)}.\n\n{text}",
            128,
        )
        labels = [l for l in result.get("labels", []) if l in taxonomy][:max_items]
        if not labels:
            raise RuntimeError("Groq classification returned no labels within the given taxonomy")
        return ClassificationResult(labels=labels, confidence=float(result.get("confidence", 0.0)))

    async def canonicalize(self, text: str) -> str:
        result = await self._tool_call(
            "canonical_title",
            "A clean, canonical title for this trend concept.",
            {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": (
                            "Title Case, concise (under ~6 words), naming the underlying "
                            "concept rather than repeating the input verbatim — e.g. "
                            "'run clubs' / 'running clubs' -> 'Run Club Culture'."
                        ),
                    },
                },
                "required": ["title"],
            },
            f"Give this trend a clean canonical title:\n\n{text}",
            64,
        )
        title = result.get("title")
        if not title:
            raise RuntimeError("Groq response did not include a title")
        return title

    async def extract_attributes(self, text: str) -> dict[str, list[str]]:
        result = await self._tool_call(
            "product_attributes",
            "Structured attributes for a catalog product listing or trend description.",
            {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string", "enum": CATEGORY_TAXONOMY,
                        "description": "Single best-fit category from the fixed taxonomy.",
                    },
                    "tags": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "Up to 5 short, lowercase descriptive tags, freeform — not from a fixed list, for display only.",
                    },
                    "use_case": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "What this is used for/during, e.g. 'post-workout recovery'.",
                    },
                    "material": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "Materials mentioned or clearly implied, e.g. 'EVA foam'. Empty if none.",
                    },
                    "occasion": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "Occasions/contexts this fits, e.g. 'loungewear'. Empty if none.",
                    },
                    "target_activity": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "Activities this is aimed at, e.g. 'running'. Empty if none.",
                    },
                    "style_tags": {
                        "type": "array", "items": {"type": "string"}, "maxItems": 5,
                        "description": "Style/aesthetic descriptors, e.g. 'athletic', 'minimalist'. Empty if none.",
                    },
                },
                "required": ["category", "tags", "use_case", "material", "occasion", "target_activity", "style_tags"],
            },
            "Extract structured attributes for this product or trend description. Only "
            "use information present in the text — never invent specifics that aren't "
            "stated; leave a field as an empty array if the text doesn't support it.\n\n" + text,
            512,
        )
        category = result.get("category")
        if category not in CATEGORY_TAXONOMY:
            raise RuntimeError(f"Groq returned an out-of-taxonomy category: {category!r}")
        return {
            "category": [category],
            "tags": list(result.get("tags", [])),
            "use_case": list(result.get("use_case", [])),
            "material": list(result.get("material", [])),
            "occasion": list(result.get("occasion", [])),
            "target_activity": list(result.get("target_activity", [])),
            "style_tags": list(result.get("style_tags", [])),
        }

    async def infer_audience_description(self, text: str) -> str:
        result = await self._tool_call(
            "audience_description",
            "A short description of who is engaging with this trend.",
            {
                "type": "object",
                "properties": {
                    "description": {
                        "type": "string",
                        "description": (
                            "One sentence, e.g. 'Active-lifestyle consumers, 25-40, US' — "
                            "demographic/psychographic terms, not a restatement of the trend itself."
                        ),
                    },
                },
                "required": ["description"],
            },
            f"Who is the likely audience engaging with this trend?\n\n{text}",
            128,
        )
        description = result.get("description")
        if not description:
            raise RuntimeError("Groq response did not include a description")
        return description

    async def score_novelty(self, text: str) -> float:
        result = await self._tool_call(
            "novelty_score",
            "How novel this concept is as a market trend, not as a lifelong existing norm.",
            {
                "type": "object",
                "properties": {
                    "novelty": {
                        "type": "number", "minimum": 0, "maximum": 1,
                        "description": (
                            "0 = this describes a long-established, mature market category or behavior "
                            "(e.g. 'jeans', 'coffee'). 1 = a genuinely new concept that didn't exist as a "
                            "distinct trend a year or two ago."
                        ),
                    },
                },
                "required": ["novelty"],
            },
            f"Rate how novel this trend concept is:\n\n{text}",
            64,
        )
        return float(result.get("novelty", 0.0))

    async def generate_explanation(self, evidence: dict) -> ExplanationText:
        result = await self._tool_call(
            "explanation",
            "Why this trend matched this client, constrained strictly to the given evidence.",
            {
                "type": "object",
                "properties": {
                    "why_matched": {
                        "type": "string",
                        "description": (
                            "1-2 sentences on why this trend is relevant, citing only the given evidence "
                            "(e.g. which signals/sources, which product it fits)."
                        ),
                    },
                    "risks": {
                        "type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3,
                        "description": "Concrete caveats a reader should weigh before acting, grounded in the evidence.",
                    },
                    "suggested_next_step": {
                        "type": "string",
                        "description": "One concrete, actionable next step appropriate to the decided action.",
                    },
                },
                "required": ["why_matched", "risks", "suggested_next_step"],
            },
            "Explain this trend recommendation using ONLY the facts in the evidence below — "
            "never state a fact, statistic, or claim that isn't directly supported by it.\n\n"
            f"Evidence:\n{evidence}",
            384,
        )
        return ExplanationText(
            why_matched=result.get("why_matched", ""),
            risks=list(result.get("risks", [])),
            suggested_next_step=result.get("suggested_next_step", ""),
        )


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
    any call site. settings.llm_provider picks which one; "anthropic"
    (the default) preserves every existing deployment's behavior exactly.
    """
    global _client
    if _client is None:
        if settings.llm_provider == "groq":
            _client = GroqLLMClient()
        else:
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
