"""Moss Inference client wrapper for ProcureFlash.

Supports both real Moss SDK (when available) and local fallback implementations
for development and testing without Moss infrastructure.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional

import structlog

from procureflash.config import get_settings, MossConfig

logger = structlog.get_logger(__name__)


@dataclass
class MossMetrics:
    """Metrics for a Moss operation."""
    operation: str
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0
    cache_hit: bool = False
    error: Optional[str] = None


class MockEmbeddingModel:
    """Mock embedding model using deterministic hashing for consistent vectors."""

    def __init__(self, dim: int = 1024):
        self.dim = dim

    async def embed(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        """Generate deterministic embeddings from text hashes."""
        embeddings = []
        for text in texts:
            # Create deterministic "embedding" from text hash
            hash_obj = hashlib.sha256(text.encode())
            hash_bytes = hash_obj.digest()

            # Expand to desired dimension
            vec = []
            for i in range(self.dim):
                byte_idx = i % len(hash_bytes)
                # Normalize to [-1, 1] range
                val = (hash_bytes[byte_idx] / 127.5) - 1.0
                vec.append(val)

            # Add some semantic similarity based on keywords
            vec = self._add_semantic_bias(vec, text.lower())
            embeddings.append(vec)

        return embeddings

    def _add_semantic_bias(self, vec: list[float], text: str) -> list[float]:
        """Add semantic bias based on keywords for more realistic retrieval."""
        keywords = {
            "payment": [0, 1, 2, 3, 4, 5],
            "net": [0, 1, 2],
            "30": [6, 7, 8],
            "45": [9, 10, 11],
            "60": [12, 13, 14],
            "price": [15, 16, 17, 18],
            "variance": [19, 20, 21],
            "percent": [22, 23],
            "iso": [24, 25, 26],
            "9001": [27, 28],
            "certification": [29, 30],
            "delivery": [31, 32, 33],
            "sla": [34, 35, 36],
            "indemnification": [37, 38, 39],
            "liability": [40, 41, 42],
            "termination": [43, 44, 45],
            "confidential": [46, 47, 48],
            "force": [49, 50],
            "majeure": [51, 52],
            "governing": [53, 54],
            "law": [55, 56],
            "discount": [57, 58, 59],
            "exception": [60, 61],
            "breach": [62, 63],
        }

        for kw, indices in keywords.items():
            if kw in text:
                for idx in indices:
                    if idx < len(vec):
                        vec[idx] += 0.5  # Boost similarity

        # Renormalize
        norm = sum(v * v for v in vec) ** 0.5
        if norm > 0:
            vec = [v / norm for v in vec]

        return vec


class MockInferenceEngine:
    """Mock inference engine for Tier 1/2/3 operations."""

    def __init__(self, config: MossConfig):
        self.config = config

    async def generate(
        self,
        prompt: str,
        model: str,
        max_tokens: int = 1024,
        temperature: float = 0.1,
        json_mode: bool = True,
    ) -> dict[str, Any]:
        """Generate mock response based on prompt type."""
        if "slm-extractor" in model or "extractor" in model:
            return self._mock_extraction(prompt)
        elif "fastlane" in model or "reasoner" in model:
            if "strategize" in prompt.lower() or "strategy" in prompt.lower():
                return self._mock_strategy(prompt)
            else:
                return self._mock_reasoning(prompt)
        elif "summarizer" in model:
            return {"summary": prompt[:max_length] if (max_length := max_tokens) else prompt[:500]}
        else:
            return {"text": "Mock response"}

    async def stream(
        self,
        prompt: str,
        model: str,
        max_tokens: int = 1024,
        temperature: float = 0.1,
    ) -> AsyncIterator[str]:
        """Stream mock tokens."""
        result = await self.generate(prompt, model, max_tokens, temperature, json_mode=False)
        text = json.dumps(result) if isinstance(result, dict) else str(result)
        for chunk in [text[i:i+10] for i in range(0, len(text), 10)]:
            yield chunk
            await asyncio.sleep(0.001)

    async def embed(
        self,
        texts: list[str],
        model: str,
        batch_size: int = 32,
    ) -> list[list[float]]:
        """Embed texts using mock embedding model."""
        embedder = MockEmbeddingModel()
        return await embedder.embed(texts, batch_size)

    def _mock_extraction(self, prompt: str) -> dict[str, Any]:
        """Mock Tier 1 extraction."""
        # Extract document text from prompt
        doc_match = re.search(r"Document:\n(.*?)(?:\n\nReturn JSON|$)", prompt, re.DOTALL)
        doc_text = doc_match.group(1) if doc_match else ""

        # Simple heuristic extraction
        doc_type = "quote"
        if "invoice" in doc_text.lower():
            doc_type = "invoice"
        elif "contract" in doc_text.lower():
            doc_type = "contract"
        elif "rfq" in doc_text.lower() or "request for quote" in doc_text.lower():
            doc_type = "rfq"
        elif "purchase order" in doc_text.lower() or "po " in doc_text.lower():
            doc_type = "po"

        # Extract clauses (lines that look like terms)
        clauses = []
        for i, line in enumerate(doc_text.split("\n")):
            line = line.strip()
            if len(line) > 30 and any(kw in line.lower() for kw in
                ["payment", "price", "delivery", "term", "condition", "warranty", "liability",
                 "indemnif", "confidential", "terminat", "force majeure", "governing", "iso",
                 "certif", "discount", "penalty", "sla"]):
                clauses.append({
                    "id": f"clause_{i}",
                    "type": "term",
                    "text": line,
                    "category": self._categorize_clause(line),
                })

        # If no clauses found, create some defaults
        if not clauses:
            clauses = [
                {"id": "clause_0", "type": "payment_terms", "text": "Payment terms: Net 30 days", "category": "payment_terms"},
                {"id": "clause_1", "type": "price_variance", "text": "Price variance not to exceed 5%", "category": "price_variance"},
                {"id": "clause_2", "type": "delivery", "text": "Delivery within 14 business days", "category": "delivery"},
            ]

        return {
            "doc_type": doc_type,
            "parties": {"buyer": "ProcureFlash Corp", "vendor": "Acme Industrial Supplies"},
            "line_items": [
                {"description": "Industrial Supplies", "quantity": 100, "unit_price": 50.0, "total": 5000.0, "sku": "IND-001"},
                {"description": "Safety Equipment", "quantity": 50, "unit_price": 75.0, "total": 3750.0, "sku": "SAF-002"},
            ],
            "clauses": clauses,
            "totals": {"subtotal": 8750.0, "tax": 700.0, "total": 9450.0, "currency": "USD"},
            "dates": {"issue_date": "2026-12-15", "due_date": "2027-01-14", "delivery_date": "2026-12-30"},
            "payment_terms": "Net 30",
            "compliance_flags": [],
        }

    def _categorize_clause(self, text: str) -> str:
        """Categorize clause based on keywords."""
        text_lower = text.lower()
        if any(kw in text_lower for kw in ["payment", "net ", "payable"]):
            return "payment_terms"
        if any(kw in text_lower for kw in ["price", "variance", "percent", "%", "increase"]):
            return "price_variance"
        if any(kw in text_lower for kw in ["delivery", "ship", "sla", "on-time", "lead time"]):
            return "delivery"
        if any(kw in text_lower for kw in ["iso", "certif", "quality"]):
            return "certification"
        if any(kw in text_lower for kw in ["indemnif", "liability", "damage"]):
            return "liability"
        if any(kw in text_lower for kw in ["terminat", "cancel"]):
            return "termination"
        if any(kw in text_lower for kw in ["confidential", "non-disclos", "nda"]):
            return "confidentiality"
        if any(kw in text_lower for kw in ["force majeure", "act of god"]):
            return "force_majeure"
        if any(kw in text_lower for kw in ["governing", "jurisdiction", "law"]):
            return "governing_law"
        if any(kw in text_lower for kw in ["discount", "rebate", "volume"]):
            return "discount"
        if any(kw in text_lower for kw in ["penalty", "late", "breach"]):
            return "penalty"
        if any(kw in text_lower for kw in ["warranty", "guarantee"]):
            return "warranty"
        return "general"

    def _mock_reasoning(self, prompt: str) -> dict[str, Any]:
        """Mock Tier 2 compliance reasoning."""
        # Extract clause and policies from prompt
        clause_match = re.search(r"CLAUSE TO AUDIT:\n(.*?)(?:\n\nAPPLICABLE POLICIES:|$)", prompt, re.DOTALL)
        clause = clause_match.group(1).strip() if clause_match else ""

        policy_match = re.search(r"APPLICABLE POLICIES:\n(.*?)(?:\n\nRELEVANT HISTORY:|$)", prompt, re.DOTALL)
        policies_text = policy_match.group(1).strip() if policy_match else ""

        history_match = re.search(r"RELEVANT HISTORY:\n(.*?)$", prompt, re.DOTALL)
        history_text = history_match.group(1).strip() if history_match else ""

        clause_lower = clause.lower()

        # Simple rule-based verdict
        violations = []
        policy_citations = []
        history_citations = []

        # Check payment terms
        if "net 30" in clause_lower or "payment" in clause_lower:
            if "net 45" in clause_lower or "net 60" in clause_lower:
                violations.append("Payment terms exceed Net-30 policy")
                policy_citations.append({
                    "policy_id": "POL-PAY-001",
                    "excerpt": "All vendor payments must be Net-30 terms",
                    "relevance": 0.95,
                })
                if "acme" in history_text.lower() and "net-45" in history_text.lower():
                    history_citations.append({
                        "history_id": "HIST-ACME-001",
                        "excerpt": "Acme granted Net-45 exception on PO-2026-045",
                        "relevance": 0.85,
                    })

        # Check price variance
        if "price" in clause_lower and ("variance" in clause_lower or "increase" in clause_lower or "%" in clause_lower):
            # Extract percentage
            pct_match = re.search(r"(\d+(?:\.\d+)?)\s*%", clause)
            if pct_match:
                pct = float(pct_match.group(1))
                if pct > 5:
                    violations.append(f"Price variance {pct}% exceeds 5% policy limit")
                    policy_citations.append({
                        "policy_id": "POL-PRICE-001",
                        "excerpt": "Maximum price variance from contracted rates: 5%",
                        "relevance": 0.98,
                    })
                    if "acme" in history_text.lower() and "discount" in history_text.lower():
                        history_citations.append({
                            "history_id": "HIST-ACME-002",
                            "excerpt": "Acme granted 3% volume discount Q4 2026",
                            "relevance": 0.90,
                        })

        # Check ISO certification
        if "iso" in clause_lower or "certification" in clause_lower:
            if "missing" in clause_lower or "not provided" in clause_lower or "absent" in clause_lower:
                violations.append("ISO 9001 certification required but not provided")
                policy_citations.append({
                    "policy_id": "POL-QUAL-001",
                    "excerpt": "ISO 9001 certification mandatory for all vendors",
                    "relevance": 0.99,
                })

        if violations:
            status = "violation"
            severity = "high" if len(violations) > 1 else "medium"
            suggested_action = "counter_offer"
        else:
            status = "compliant"
            severity = "low"
            suggested_action = "accept"

        return {
            "status": status,
            "severity": severity,
            "confidence": 0.92 if violations else 0.98,
            "policy_citations": policy_citations,
            "history_citations": history_citations,
            "violation_details": "; ".join(violations) if violations else None,
            "suggested_action": suggested_action,
            "counter_terms": {
                "payment_terms": "Net-30",
                "price_variance": "3% discount to offset",
                "iso_certification": "Required before delivery",
            } if violations else {},
        }

    def _mock_strategy(self, prompt: str) -> dict[str, Any]:
        """Mock Tier 3 negotiation strategy."""
        return {
            "approach": "collaborative",
            "counter_offer": {
                "terms": {
                    "payment_terms": "Net-30",
                    "price_adjustment": "-3%",
                    "iso_deadline": "Before first delivery",
                },
                "rationale": "Based on historical 3% discount granted Q4 2026 and policy requirements",
            },
            "concessions_acceptable": ["Extend delivery by 3 days", "Accept Net-35 if early pay discount offered"],
            "walk_away_conditions": ["Refusal on ISO certification", "Price variance > 5% without justification"],
            "escalation_path": ["Procurement Manager", "Legal Counsel", "VP Supply Chain"],
            "timeline_days": 5,
        }


class MossClient:
    """
    Wrapper around Moss SDK with metrics, retry logic, and local-only enforcement.
    Falls back to mock implementation when Moss SDK is not available.
    """

    def __init__(self, config: MossConfig | None = None):
        self.config = config or get_settings().moss
        self._client: Optional[Any] = None
        self._retrieval: Optional[Any] = None
        self._inference: Optional[MockInferenceEngine] = None
        self._initialized = False
        self._use_mock = False

    async def initialize(self) -> None:
        """Initialize Moss client and sub-components."""
        if self._initialized:
            return

        logger.info("initializing_moss_client", endpoint=self.config.endpoint)

        # Try to import and use real Moss SDK
        try:
            from moss import MossClient as BaseMossClient
            from moss.retrieval import RetrievalIndex
            from moss.inference import InferenceEngine

            self._client = BaseMossClient(
                endpoint=self.config.endpoint,
                local_only=self.config.local_only,
                cache_dir=self.config.cache_dir,
                timeout=self.config.timeout,
            )

            self._retrieval = RetrievalIndex(
                self._client,
                collections=self.config.collections,
                path=self.config.cache_dir.replace("/models", "/indexes"),
            )

            self._inference = InferenceEngine(
                self._client,
                models=[
                    self.config.extractor,
                    self.config.reasoner,
                    self.config.summarizer,
                    self.config.embedding,
                ],
            )
            logger.info("moss_sdk_initialized")
        except (ImportError, AttributeError, Exception) as e:
            logger.warning("moss_sdk_unavailable_using_mock", error=str(e))
            self._use_mock = True
            self._inference = MockInferenceEngine(self.config)

        # Warm up
        await self._warmup()

        self._initialized = True
        logger.info("moss_client_initialized", mock_mode=self._use_mock)

    async def _warmup(self) -> None:
        """Warm up models with dummy requests."""
        logger.info("warming_up_models")
        try:
            await self.embed_texts(["warmup"])
            await self.extract("warmup document")
            await self.reason("warmup clause", ["warmup policy"])
            logger.info("models_warmed_up")
        except Exception as e:
            logger.warning("warmup_failed", error=str(e))

    async def close(self) -> None:
        """Close Moss client connections."""
        if self._client and not self._use_mock:
            await self._client.close()
        self._initialized = False
        logger.info("moss_client_closed")

    # ===========================================
    # Embedding
    # ===========================================

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed multiple texts using Moss embedding model or mock."""
        start = time.perf_counter()
        try:
            if self._use_mock:
                embedder = MockEmbeddingModel()
                embeddings = await embedder.embed(texts, self.config.embedding_batch_size)
            else:
                embeddings = await self._inference.embed(
                    texts,
                    model=self.config.embedding,
                    batch_size=self.config.embedding_batch_size,
                )
            latency = (time.perf_counter() - start) * 1000
            logger.debug("embedding_complete", count=len(texts), latency_ms=latency)
            return embeddings
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("embedding_failed", latency_ms=latency, error=str(e))
            raise

    async def embed_text(self, text: str) -> list[float]:
        """Embed a single text."""
        return (await self.embed_texts([text]))[0]

    # ===========================================
    # Retrieval (delegates to QdrantRetrieval)
    # ===========================================

    async def retrieve(
        self,
        query: str,
        collection: str,
        top_k: int | None = None,
        score_threshold: float | None = None,
        filter_: dict | None = None,
    ) -> list[dict[str, Any]]:
        """
        Hybrid retrieval: sparse (BM25) filter -> dense (Moss) rerank.

        Note: This delegates to QdrantRetrieval for actual retrieval.
        This method is kept for API compatibility.
        """
        # In production, this would use self._retrieval
        # For now, return empty - actual retrieval is via QdrantRetrieval
        return []

    async def retrieve_multi(
        self,
        query: str,
        collections: list[str] | None = None,
        top_k: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Retrieve from multiple collections in parallel."""
        collections = collections or self.config.collections
        return {col: [] for col in collections}

    # ===========================================
    # Inference - Tier 1: Extraction
    # ===========================================

    async def extract(self, document_text: str, doc_type: str | None = None) -> dict[str, Any]:
        """
        Tier 1: Fast extraction using SLM.
        Returns structured JSON: doc_type, parties, line_items, clauses, totals, dates.
        """
        start = time.perf_counter()
        prompt = self._build_extraction_prompt(document_text, doc_type)

        try:
            result = await self._inference.generate(
                prompt=prompt,
                model=self.config.extractor,
                max_tokens=self.config.extraction_max_tokens,
                temperature=self.config.temperature,
                json_mode=True,
            )
            latency = (time.perf_counter() - start) * 1000
            logger.debug("extraction_complete", latency_ms=latency)
            return result
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("extraction_failed", latency_ms=latency, error=str(e))
            raise

    def _build_extraction_prompt(self, text: str, doc_type: str | None) -> str:
        """Build extraction prompt for SLM."""
        type_hint = f"Document type hint: {doc_type}\n" if doc_type else ""
        return f"""Extract structured data from this procurement document.

{type_hint}
Document:
{text}

Return JSON with:
- doc_type: "quote" | "invoice" | "contract" | "rfq" | "po" | "unknown"
- parties: {{buyer: str, vendor: str}}
- line_items: [{{description: str, quantity: int, unit_price: float, total: float, sku: str?}}]
- clauses: [{{id: str, type: str, text: str, category: str}}]
- totals: {{subtotal: float, tax: float, total: float, currency: str}}
- dates: {{issue_date: str?, due_date: str?, delivery_date: str?}}
- payment_terms: str?
- compliance_flags: [str]"""

    # ===========================================
    # Inference - Tier 2: Compliance Reasoning
    # ===========================================

    async def reason(
        self,
        clause: str,
        policy_clauses: list[str],
        history_clauses: list[str] | None = None,
        stream: bool | None = None,
    ) -> dict[str, Any] | AsyncIterator[str]:
        """
        Tier 2: Compliance verdict with citations using fastlane-1.
        Returns verdict or streams tokens if stream=True.
        """
        stream = stream if stream is not None else self.config.stream_verdicts
        start = time.perf_counter()

        prompt = self._build_reasoning_prompt(clause, policy_clauses, history_clauses)

        try:
            if stream:
                return self._stream_reason(prompt, start)
            else:
                result = await self._inference.generate(
                    prompt=prompt,
                    model=self.config.reasoner,
                    max_tokens=self.config.reasoning_max_tokens,
                    temperature=self.config.temperature,
                    json_mode=True,
                )
                latency = (time.perf_counter() - start) * 1000
                logger.debug("reasoning_complete", latency_ms=latency)
                return result
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("reasoning_failed", latency_ms=latency, error=str(e))
            raise

    async def _stream_reason(self, prompt: str, start: float) -> AsyncIterator[str]:
        """Stream reasoning tokens."""
        async for token in self._inference.stream(
            prompt=prompt,
            model=self.config.reasoner,
            max_tokens=self.config.reasoning_max_tokens,
            temperature=self.config.temperature,
        ):
            yield token

        latency = (time.perf_counter() - start) * 1000
        logger.debug("reasoning_stream_complete", latency_ms=latency)

    def _build_reasoning_prompt(
        self,
        clause: str,
        policy_clauses: list[str],
        history_clauses: list[str] | None,
    ) -> str:
        """Build compliance reasoning prompt."""
        policy_text = "\n\n".join(f"[POLICY {i}] {c}" for i, c in enumerate(policy_clauses))
        history_text = ""
        if history_clauses:
            history_text = "\n\nRELEVANT HISTORY:\n" + "\n\n".join(
                f"[HISTORY {i}] {c}" for i, c in enumerate(history_clauses)
            )

        return f"""You are a procurement compliance auditor. Analyze the clause against policies and history.

CLAUSE TO AUDIT:
{clause}

APPLICABLE POLICIES:
{policy_text}
{history_text}

Return JSON verdict:
{{
  "status": "compliant" | "violation" | "needs_review",
  "severity": "low" | "medium" | "high" | "critical",
  "confidence": 0.0-1.0,
  "policy_citations": [{{"policy_id": str, "excerpt": str, "relevance": float}}],
  "history_citations": [{{"history_id": str, "excerpt": str, "relevance": float}}],
  "violation_details": str?,
  "suggested_action": "accept" | "counter_offer" | "escalate" | "request_clarification",
  "counter_terms": {{}}?
}}"""

    # ===========================================
    # Inference - Tier 3: Strategy (Escalation)
    # ===========================================

    async def strategize(
        self,
        violations: list[dict[str, Any]],
        vendor_context: dict[str, Any],
        negotiation_history: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        Tier 3: Negotiation strategy for escalated cases.
        Uses fastlane-1 or local LLM fallback.
        """
        start = time.perf_counter()
        prompt = self._build_strategy_prompt(violations, vendor_context, negotiation_history)

        try:
            result = await self._inference.generate(
                prompt=prompt,
                model=self.config.reasoner,  # or fallback model
                max_tokens=self.config.strategy_max_tokens,
                temperature=0.3,
                json_mode=True,
            )
            latency = (time.perf_counter() - start) * 1000
            logger.debug("strategy_complete", latency_ms=latency)
            return result
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("strategy_failed", latency_ms=latency, error=str(e))
            raise

    def _build_strategy_prompt(
        self,
        violations: list[dict[str, Any]],
        vendor_context: dict[str, Any],
        history: list[dict[str, Any]],
    ) -> str:
        return f"""Generate negotiation strategy for procurement compliance violations.

VIOLATIONS:
{violations}

VENDOR CONTEXT:
{vendor_context}

NEGOTIATION HISTORY:
{history}

Return JSON strategy:
{{
  "approach": "collaborative" | "firm" | "escalate",
  "counter_offer": {{"terms": {{}}, "rationale": str}},
  "concessions_acceptable": [str],
  "walk_away_conditions": [str],
  "escalation_path": [str],
  "timeline_days": int
}}"""

    # ===========================================
    # Summarization (for checkpoints)
    # ===========================================

    async def summarize(self, text: str, max_length: int = 500) -> str:
        """Summarize negotiation round for checkpoint compression."""
        start = time.perf_counter()
        try:
            result = await self._inference.generate(
                prompt=f"Summarize this negotiation round in {max_length} chars:\n{text}",
                model=self.config.summarizer,
                max_tokens=max_length,
                temperature=0.1,
            )
            latency = (time.perf_counter() - start) * 1000
            logger.debug("summarization_complete", latency_ms=latency)
            return result.get("summary", result.get("text", ""))
        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("summarization_failed", latency_ms=latency, error=str(e))
            raise


# Global client instance
_moss_client: MossClient | None = None


async def get_moss_client() -> MossClient:
    """Get or create global Moss client."""
    global _moss_client
    if _moss_client is None:
        _moss_client = MossClient()
        await _moss_client.initialize()
    return _moss_client


@asynccontextmanager
async def moss_lifespan():
    """Lifespan manager for FastAPI."""
    client = await get_moss_client()
    try:
        yield client
    finally:
        await client.close()
        global _moss_client
        _moss_client = None