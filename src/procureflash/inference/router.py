"""Inference routing logic for multi-tier pipeline."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from procureflash.inference.tier1_extractor import Tier1Extractor, ExtractionResult
from procureflash.inference.tier2_reasoner import Tier2Reasoner, VerdictResult, StreamingVerdict
from procureflash.inference.tier3_escalation import Tier3Escalation, EscalationStrategy

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class PipelineResult:
    """Complete pipeline result."""
    extraction: ExtractionResult
    verdicts: list[VerdictResult]
    strategy: EscalationStrategy | None
    escalated: bool
    total_latency_ms: float
    stage_latencies: dict[str, float]


class InferenceRouter:
    """
    Routes documents through the multi-tier inference pipeline.

    Flow:
    1. Tier 1: Extract structured data from document
    2. For each clause: Retrieve policies/history → Tier 2 verdict
    3. Check escalation criteria → Tier 3 strategy if needed
    4. Return complete result
    """

    def __init__(self):
        self.tier1 = Tier1Extractor()
        self.tier2 = Tier2Reasoner()
        self.tier3 = Tier3Escalation()

    async def process_document(
        self,
        document_text: str,
        doc_type_hint: str | None = None,
        policy_retriever: Any = None,  # Callable for policy retrieval
        history_retriever: Any = None,  # Callable for history retrieval
    ) -> PipelineResult:
        """
        Process document through full inference pipeline.

        Args:
            document_text: Raw document text
            doc_type_hint: Optional document type hint
            policy_retriever: Async function(query, top_k) -> list[policy_clauses]
            history_retriever: Async function(query, top_k) -> list[history_clauses]

        Returns:
            PipelineResult with extraction, verdicts, and optional strategy
        """
        import time
        total_start = time.perf_counter()
        stage_latencies = {}

        # Tier 1: Extraction
        t1_start = time.perf_counter()
        extraction = await self.tier1.extract(document_text, doc_type_hint)
        stage_latencies["extraction_ms"] = (time.perf_counter() - t1_start) * 1000

        # Tier 2: Verdict for each clause
        t2_start = time.perf_counter()
        verdicts = []

        for clause in extraction.clauses:
            clause_text = clause.get("text", "")
            clause_id = clause.get("id", "unknown")

            # Retrieve relevant policies and history
            policy_clauses = []
            history_clauses = []

            if policy_retriever:
                policy_clauses = await policy_retriever(clause_text, top_k=5)
            if history_retriever:
                history_clauses = await history_retriever(clause_text, top_k=5)

            verdict = await self.tier2.reason(
                clause=clause_text,
                clause_id=clause_id,
                policy_clauses=policy_clauses,
                history_clauses=history_clauses,
                stream=False,
            )
            verdicts.append(verdict)

        stage_latencies["verdict_ms"] = (time.perf_counter() - t2_start) * 1000

        # Check escalation
        escalated = self.tier3.should_escalate(verdicts)

        # Tier 3: Strategy (if escalated)
        strategy = None
        if escalated:
            t3_start = time.perf_counter()
            violations = [
                {
                    "clause_id": v.clause_id,
                    "severity": v.severity,
                    "details": v.violation_details,
                    "suggested_action": v.suggested_action,
                }
                for v in verdicts if v.status == "violation"
            ]

            vendor_context = {
                "vendor_name": extraction.parties.get("vendor", "Unknown"),
                "doc_type": extraction.doc_type,
                "total_value": extraction.totals.get("total", 0),
            }

            negotiation_history = []  # Would be loaded from memory

            strategy = await self.tier3.strategize(violations, vendor_context, negotiation_history)
            stage_latencies["strategy_ms"] = (time.perf_counter() - t3_start) * 1000

        total_latency = (time.perf_counter() - total_start) * 1000
        stage_latencies["total_ms"] = total_latency

        logger.info("pipeline_complete",
                   doc_type=extraction.doc_type,
                   clause_count=len(extraction.clauses),
                   violation_count=len([v for v in verdicts if v.status == "violation"]),
                   escalated=escalated,
                   total_latency_ms=total_latency)

        return PipelineResult(
            extraction=extraction,
            verdicts=verdicts,
            strategy=strategy,
            escalated=escalated,
            total_latency_ms=total_latency,
            stage_latencies=stage_latencies,
        )

    async def process_document_streaming(
        self,
        document_text: str,
        doc_type_hint: str | None = None,
        policy_retriever: Any = None,
        history_retriever: Any = None,
    ):
        """
        Process document with streaming verdicts.

        Yields:
            - ExtractionResult (first)
            - StreamingVerdict tokens for each clause
            - Optional EscalationStrategy (last)
        """
        import time
        total_start = time.perf_counter()

        # Tier 1: Extraction
        extraction = await self.tier1.extract(document_text, doc_type_hint)
        yield {"type": "extraction", "data": extraction}

        # Tier 2: Streaming verdicts
        all_verdicts = []
        for clause in extraction.clauses:
            clause_text = clause.get("text", "")
            clause_id = clause.get("id", "unknown")

            policy_clauses = []
            history_clauses = []

            if policy_retriever:
                policy_clauses = await policy_retriever(clause_text, top_k=5)
            if history_retriever:
                history_clauses = await history_retriever(clause_text, top_k=5)

            async for token in self.tier2.reason(
                clause=clause_text,
                clause_id=clause_id,
                policy_clauses=policy_clauses,
                history_clauses=history_clauses,
                stream=True,
            ):
                yield {"type": "verdict_token", "clause_id": clause_id, "token": token}

                if token.is_complete and token.partial_result:
                    all_verdicts.append(token.partial_result)

        # Check escalation
        escalated = self.tier3.should_escalate(all_verdicts)

        if escalated:
            violations = [
                {
                    "clause_id": v.clause_id,
                    "severity": v.severity,
                    "details": v.violation_details,
                    "suggested_action": v.suggested_action,
                }
                for v in all_verdicts if v.status == "violation"
            ]

            vendor_context = {
                "vendor_name": extraction.parties.get("vendor", "Unknown"),
                "doc_type": extraction.doc_type,
                "total_value": extraction.totals.get("total", 0),
            }

            negotiation_history = []

            strategy = await self.tier3.strategize(violations, vendor_context, negotiation_history)
            yield {"type": "strategy", "data": strategy}

        total_latency = (time.perf_counter() - total_start) * 1000
        yield {"type": "complete", "total_latency_ms": total_latency}


# Convenience function
async def process_document(
    document_text: str,
    doc_type_hint: str | None = None,
    policy_retriever: Any = None,
    history_retriever: Any = None,
) -> PipelineResult:
    """Convenience function for full pipeline."""
    router = InferenceRouter()
    return await router.process_document(document_text, doc_type_hint, policy_retriever, history_retriever)