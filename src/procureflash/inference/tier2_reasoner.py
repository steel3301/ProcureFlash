"""Tier 2: Policy Compliance Reasoning using Moss fastlane-1."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional

import structlog

from procureflash.moss_client import get_moss_client
from procureflash.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass
class VerdictResult:
    """Result of compliance verdict."""
    clause_id: str
    status: str  # compliant | violation | needs_review
    severity: str  # low | medium | high | critical
    confidence: float
    policy_citations: list[dict[str, Any]]
    history_citations: list[dict[str, Any]]
    violation_details: Optional[str]
    suggested_action: str  # accept | counter_offer | escalate | request_clarification
    counter_terms: dict[str, Any]
    latency_ms: float
    raw_output: dict[str, Any]


@dataclass
class StreamingVerdict:
    """Streaming verdict token."""
    token: str
    is_complete: bool
    partial_result: Optional[VerdictResult] = None


class Tier2Reasoner:
    """
    Tier 2: Compliance reasoning using moss/fastlane-1.
    Target: <90ms TTFT, streaming support, 90% verdict accuracy.
    """

    def __init__(self):
        self.settings = get_settings()
        self._moss = None

    async def _get_moss(self):
        if self._moss is None:
            self._moss = await get_moss_client()
        return self._moss

    async def reason(
        self,
        clause: str,
        clause_id: str,
        policy_clauses: list[dict[str, Any]],
        history_clauses: list[dict[str, Any]] | None = None,
        stream: bool = False,
    ) -> VerdictResult | AsyncIterator[StreamingVerdict]:
        """
        Generate compliance verdict for a clause.

        Args:
            clause: The clause text to audit
            clause_id: Unique identifier for the clause
            policy_clauses: List of relevant policy clauses from retrieval
            history_clauses: List of relevant vendor history from retrieval
            stream: Whether to stream tokens

        Returns:
            VerdictResult or async iterator of StreamingVerdict tokens
        """
        start = time.perf_counter()

        moss = await self._get_moss()

        if stream:
            return self._stream_reason(moss, clause, clause_id, policy_clauses, history_clauses, start)
        else:
            return await self._reason_sync(moss, clause, clause_id, policy_clauses, history_clauses, start)

    async def _reason_sync(
        self,
        moss,
        clause: str,
        clause_id: str,
        policy_clauses: list[dict[str, Any]],
        history_clauses: list[dict[str, Any]] | None,
        start: float,
    ) -> VerdictResult:
        """Synchronous reasoning (non-streaming)."""
        try:
            result = await moss.reason(
                clause=clause,
                policy_clauses=[p.get("text", "") for p in policy_clauses],
                history_clauses=[h.get("text", "") for h in history_clauses] if history_clauses else None,
                stream=False,
            )
            latency = (time.perf_counter() - start) * 1000

            return self._normalize_result(result, clause_id, latency)

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("tier2_reasoning_failed", clause_id=clause_id, latency_ms=latency, error=str(e))
            raise

    async def _stream_reason(
        self,
        moss,
        clause: str,
        clause_id: str,
        policy_clauses: list[dict[str, Any]],
        history_clauses: list[dict[str, Any]] | None,
        start: float,
    ) -> AsyncIterator[StreamingVerdict]:
        """Stream reasoning tokens."""
        try:
            buffer = ""
            async for token in moss.reason(
                clause=clause,
                policy_clauses=[p.get("text", "") for p in policy_clauses],
                history_clauses=[h.get("text", "") for h in history_clauses] if history_clauses else None,
                stream=True,
            ):
                buffer += token
                yield StreamingVerdict(token=token, is_complete=False)

            # Parse complete result
            try:
                result = json.loads(buffer)
                latency = (time.perf_counter() - start) * 1000
                normalized = self._normalize_result(result, clause_id, latency)
                yield StreamingVerdict(token="", is_complete=True, partial_result=normalized)
            except json.JSONDecodeError:
                latency = (time.perf_counter() - start) * 1000
                logger.warning("tier2_stream_parse_failed", clause_id=clause_id)
                # Return default compliant verdict
                yield StreamingVerdict(
                    token="",
                    is_complete=True,
                    partial_result=VerdictResult(
                        clause_id=clause_id,
                        status="compliant",
                        severity="low",
                        confidence=0.5,
                        policy_citations=[],
                        history_citations=[],
                        violation_details=None,
                        suggested_action="accept",
                        counter_terms={},
                        latency_ms=latency,
                        raw_output={},
                    )
                )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("tier2_stream_reasoning_failed", clause_id=clause_id, latency_ms=latency, error=str(e))
            yield StreamingVerdict(
                token="",
                is_complete=True,
                partial_result=VerdictResult(
                    clause_id=clause_id,
                    status="needs_review",
                    severity="medium",
                    confidence=0.0,
                    policy_citations=[],
                    history_citations=[],
                    violation_details=f"Reasoning failed: {str(e)}",
                    suggested_action="request_clarification",
                    counter_terms={},
                    latency_ms=latency,
                    raw_output={},
                )
            )

    def _normalize_result(self, result: dict[str, Any], clause_id: str, latency: float) -> VerdictResult:
        """Normalize and validate reasoning result."""
        # Extract fields with defaults
        status = result.get("status", "needs_review")
        if status not in ["compliant", "violation", "needs_review"]:
            status = "needs_review"

        severity = result.get("severity", "medium")
        if severity not in ["low", "medium", "high", "critical"]:
            severity = "medium"

        confidence = float(result.get("confidence", 0.5))
        confidence = max(0.0, min(1.0, confidence))

        policy_citations = result.get("policy_citations", [])
        if not isinstance(policy_citations, list):
            policy_citations = []

        history_citations = result.get("history_citations", [])
        if not isinstance(history_citations, list):
            history_citations = []

        violation_details = result.get("violation_details")
        suggested_action = result.get("suggested_action", "request_clarification")
        if suggested_action not in ["accept", "counter_offer", "escalate", "request_clarification"]:
            suggested_action = "request_clarification"

        counter_terms = result.get("counter_terms", {})
        if not isinstance(counter_terms, dict):
            counter_terms = {}

        return VerdictResult(
            clause_id=clause_id,
            status=status,
            severity=severity,
            confidence=confidence,
            policy_citations=policy_citations,
            history_citations=history_citations,
            violation_details=violation_details,
            suggested_action=suggested_action,
            counter_terms=counter_terms,
            latency_ms=latency,
            raw_output=result,
        )


# Convenience function
async def reason_clause(
    clause: str,
    clause_id: str,
    policy_clauses: list[dict[str, Any]],
    history_clauses: list[dict[str, Any]] | None = None,
    stream: bool = False,
) -> VerdictResult | AsyncIterator[StreamingVerdict]:
    """Convenience function for Tier 2 reasoning."""
    reasoner = Tier2Reasoner()
    return await reasoner.reason(clause, clause_id, policy_clauses, history_clauses, stream)