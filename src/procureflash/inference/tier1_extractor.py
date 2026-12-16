"""Tier 1: Fast Document Extraction using Moss SLM."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import structlog

from procureflash.moss_client import get_moss_client
from procureflash.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass
class ExtractionResult:
    """Result of document extraction."""
    doc_type: str
    parties: dict[str, str]
    line_items: list[dict[str, Any]]
    clauses: list[dict[str, Any]]
    totals: dict[str, Any]
    dates: dict[str, Optional[str]]
    payment_terms: Optional[str]
    compliance_flags: list[str]
    raw_output: dict[str, Any]
    latency_ms: float


class Tier1Extractor:
    """
    Tier 1: Fast extraction using Moss SLM (moss/slm-extractor).
    Target: <45ms latency, 95% field accuracy.
    """

    def __init__(self):
        self.settings = get_settings()
        self._moss = None

    async def _get_moss(self):
        if self._moss is None:
            self._moss = await get_moss_client()
        return self._moss

    async def extract(self, document_text: str, doc_type_hint: Optional[str] = None) -> ExtractionResult:
        """
        Extract structured data from procurement document.

        Args:
            document_text: Raw text from PDF/document
            doc_type_hint: Optional hint (quote, invoice, contract, rfq, po)

        Returns:
            ExtractionResult with structured data
        """
        start = time.perf_counter()

        moss = await self._get_moss()
        prompt = self._build_prompt(document_text, doc_type_hint)

        try:
            result = await moss.extract(document_text, doc_type_hint)
            latency = (time.perf_counter() - start) * 1000

            # Validate and normalize
            normalized = self._normalize_result(result)

            logger.info("tier1_extraction_complete",
                       doc_type=normalized.doc_type,
                       clause_count=len(normalized.clauses),
                       line_item_count=len(normalized.line_items),
                       latency_ms=latency)

            return ExtractionResult(
                doc_type=normalized.doc_type,
                parties=normalized.parties,
                line_items=normalized.line_items,
                clauses=normalized.clauses,
                totals=normalized.totals,
                dates=normalized.dates,
                payment_terms=normalized.payment_terms,
                compliance_flags=normalized.compliance_flags,
                raw_output=result,
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("tier1_extraction_failed", latency_ms=latency, error=str(e))
            raise

    def _build_prompt(self, text: str, doc_type: Optional[str]) -> str:
        """Build extraction prompt for SLM."""
        type_hint = f"Document type hint: {doc_type}\n" if doc_type else ""
        return f"""Extract structured data from this procurement document.

{type_hint}
Document:
{text[:8000]}  # Limit context for speed

Return JSON with:
- doc_type: "quote" | "invoice" | "contract" | "rfq" | "po" | "unknown"
- parties: {{buyer: str, vendor: str}}
- line_items: [{{description: str, quantity: int, unit_price: float, total: float, sku: str?}}]
- clauses: [{{id: str, type: str, text: str, category: str}}]
- totals: {{subtotal: float, tax: float, total: float, currency: str}}
- dates: {{issue_date: str?, due_date: str?, delivery_date: str?}}
- payment_terms: str?
- compliance_flags: [str]"""

    def _normalize_result(self, result: dict[str, Any]) -> "NormalizedExtraction":
        """Normalize and validate extraction result."""
        from dataclasses import dataclass

        @dataclass
        class NormalizedExtraction:
            doc_type: str
            parties: dict[str, str]
            line_items: list[dict[str, Any]]
            clauses: list[dict[str, Any]]
            totals: dict[str, Any]
            dates: dict[str, Optional[str]]
            payment_terms: Optional[str]
            compliance_flags: list[str]

        # Ensure required fields
        doc_type = result.get("doc_type", "unknown")
        if doc_type not in ["quote", "invoice", "contract", "rfq", "po", "unknown"]:
            doc_type = "unknown"

        parties = result.get("parties", {"buyer": "", "vendor": ""})
        if not isinstance(parties, dict):
            parties = {"buyer": "", "vendor": ""}

        line_items = result.get("line_items", [])
        if not isinstance(line_items, list):
            line_items = []

        # Normalize clauses - ensure each has id, type, text, category
        clauses = result.get("clauses", [])
        normalized_clauses = []
        for i, clause in enumerate(clauses):
            if isinstance(clause, dict):
                normalized_clauses.append({
                    "id": clause.get("id", f"clause_{i}"),
                    "type": clause.get("type", clause.get("category", "general")),
                    "text": clause.get("text", ""),
                    "category": clause.get("category", clause.get("type", "general")),
                })
            elif isinstance(clause, str):
                normalized_clauses.append({
                    "id": f"clause_{i}",
                    "type": "general",
                    "text": clause,
                    "category": "general",
                })

        totals = result.get("totals", {"subtotal": 0, "tax": 0, "total": 0, "currency": "USD"})
        if not isinstance(totals, dict):
            totals = {"subtotal": 0, "tax": 0, "total": 0, "currency": "USD"}

        dates = result.get("dates", {"issue_date": None, "due_date": None, "delivery_date": None})
        if not isinstance(dates, dict):
            dates = {"issue_date": None, "due_date": None, "delivery_date": None}

        payment_terms = result.get("payment_terms")
        compliance_flags = result.get("compliance_flags", [])
        if not isinstance(compliance_flags, list):
            compliance_flags = []

        return NormalizedExtraction(
            doc_type=doc_type,
            parties=parties,
            line_items=line_items,
            clauses=normalized_clauses,
            totals=totals,
            dates=dates,
            payment_terms=payment_terms,
            compliance_flags=compliance_flags,
        )


# Convenience function
async def extract_document(document_text: str, doc_type_hint: Optional[str] = None) -> ExtractionResult:
    """Convenience function for Tier 1 extraction."""
    extractor = Tier1Extractor()
    return await extractor.extract(document_text, doc_type_hint)