"""Tier 3: Negotiation Strategy Escalation using Moss fastlane-1 or local LLM."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import structlog

from procureflash.moss_client import get_moss_client
from procureflash.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass
class EscalationStrategy:
    """Result of negotiation strategy generation."""
    approach: str  # collaborative | firm | escalate
    counter_offer: dict[str, Any]
    concessions_acceptable: list[str]
    walk_away_conditions: list[str]
    escalation_path: list[str]
    timeline_days: int
    raw_output: dict[str, Any]
    latency_ms: float


class Tier3Escalation:
    """
    Tier 3: Negotiation strategy for escalated cases.
    Triggered when: multi-clause conflicts, novel policy gaps, high-severity violations.
    Target: <500ms (async, non-blocking).
    """

    def __init__(self):
        self.settings = get_settings()
        self._moss = None

    async def _get_moss(self):
        if self._moss is None:
            self._moss = await get_moss_client()
        return self._moss

    def should_escalate(
        self,
        verdicts: list[Any],
        max_severity_threshold: str = "high",
        novel_clause_threshold: int = 3,
    ) -> bool:
        """
        Determine if case should be escalated to Tier 3.

        Args:
            verdicts: List of verdict results from Tier 2
            max_severity_threshold: Escalate if any verdict severity >= this
            novel_clause_threshold: Escalate if > this many needs_review verdicts

        Returns:
            True if escalation needed
        """
        severity_order = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        threshold_level = severity_order.get(max_severity_threshold, 2)

        max_severity = 0
        novel_count = 0

        for verdict in verdicts:
            v_severity = getattr(verdict, "severity", "medium")
            v_status = getattr(verdict, "status", "needs_review")

            severity_level = severity_order.get(v_severity, 1)
            max_severity = max(max_severity, severity_level)

            if v_status == "needs_review":
                novel_count += 1

        return max_severity >= threshold_level or novel_count > novel_clause_threshold

    async def strategize(
        self,
        violations: list[dict[str, Any]],
        vendor_context: dict[str, Any],
        negotiation_history: list[dict[str, Any]],
    ) -> EscalationStrategy:
        """
        Generate negotiation strategy for escalated cases.

        Args:
            violations: List of violation details from Tier 2
            vendor_context: Vendor profile, history, relationship info
            negotiation_history: Previous rounds in this negotiation

        Returns:
            EscalationStrategy with counter-offer and approach
        """
        start = time.perf_counter()

        moss = await self._get_moss()

        try:
            result = await moss.strategize(violations, vendor_context, negotiation_history)
            latency = (time.perf_counter() - start) * 1000

            return self._normalize_result(result, latency)

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("tier3_strategize_failed", latency_ms=latency, error=str(e))
            raise

    def _normalize_result(self, result: dict[str, Any], latency: float) -> EscalationStrategy:
        """Normalize strategy result."""
        approach = result.get("approach", "collaborative")
        if approach not in ["collaborative", "firm", "escalate"]:
            approach = "collaborative"

        counter_offer = result.get("counter_offer", {})
        if not isinstance(counter_offer, dict):
            counter_offer = {}

        concessions_acceptable = result.get("concessions_acceptable", [])
        if not isinstance(concessions_acceptable, list):
            concessions_acceptable = []

        walk_away_conditions = result.get("walk_away_conditions", [])
        if not isinstance(walk_away_conditions, list):
            walk_away_conditions = []

        escalation_path = result.get("escalation_path", [])
        if not isinstance(escalation_path, list):
            escalation_path = []

        timeline_days = int(result.get("timeline_days", 5))

        return EscalationStrategy(
            approach=approach,
            counter_offer=counter_offer,
            concessions_acceptable=concessions_acceptable,
            walk_away_conditions=walk_away_conditions,
            escalation_path=escalation_path,
            timeline_days=timeline_days,
            raw_output=result,
            latency_ms=latency,
        )


# Convenience function
async def generate_strategy(
    violations: list[dict[str, Any]],
    vendor_context: dict[str, Any],
    negotiation_history: list[dict[str, Any]],
) -> EscalationStrategy:
    """Convenience function for Tier 3 strategy generation."""
    escalation = Tier3Escalation()
    return await escalation.strategize(violations, vendor_context, negotiation_history)