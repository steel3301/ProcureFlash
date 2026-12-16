"""Action planner - generates action sequences from verdicts."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from procureflash.inference.tier2_reasoner import VerdictResult
from procureflash.inference.tier3_escalation import EscalationStrategy

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class ActionStep:
    """Single action step in plan."""
    action_type: str  # email, slack, browser, checkpoint
    tool: str  # email_tool, slack_tool, browser_tool
    method: str  # send_approval_request, post_approval_card, submit_po, etc.
    params: dict[str, Any]
    depends_on: list[int] = None  # Step indices this depends on
    retry_count: int = 3
    timeout_seconds: int = 30

    def __post_init__(self):
        if self.depends_on is None:
            self.depends_on = []


@dataclass
class ActionPlan:
    """Complete action plan."""
    steps: list[ActionStep]
    session_id: int
    round_num: int
    metadata: dict[str, Any]


class ActionPlanner:
    """
    Plans action sequences based on inference results.
    """

    def __init__(self):
        pass

    def create_plan(
        self,
        session_id: int,
        round_num: int,
        verdicts: list[VerdictResult],
        strategy: EscalationStrategy | None,
        vendor_email: str | None = None,
        vendor_slack_channel: str | None = None,
        portal_url: str | None = None,
        po_data: dict[str, Any] | None = None,
    ) -> ActionPlan:
        """
        Create action plan from verdicts and strategy.

        Args:
            session_id: Negotiation session ID
            round_num: Current round number
            verdicts: List of verdicts from Tier 2
            strategy: Optional Tier 3 strategy
            vendor_email: Vendor email for counter-offers
            vendor_slack_channel: Slack channel for approvals
            portal_url: Vendor portal URL for PO submission
            po_data: PO data for submission

        Returns:
            ActionPlan with ordered steps
        """
        steps = []
        step_idx = 0

        # Check if any violations require action
        violations = [v for v in verdicts if v.status == "violation"]
        needs_review = [v for v in verdicts if v.status == "needs_review"]

        if not violations and not needs_review:
            # All compliant - just checkpoint
            steps.append(ActionStep(
                action_type="checkpoint",
                tool="orchestrator",
                method="create_checkpoint",
                params={"session_id": session_id, "round_num": round_num},
            ))
            return ActionPlan(steps=steps, session_id=session_id, round_num=round_num, metadata={})

        # Determine primary action from most severe violation
        primary_verdict = max(violations + needs_review, key=lambda v: self._severity_score(v))

        # If escalated with strategy, use Tier 3 recommendations
        if strategy:
            return self._create_escalated_plan(
                session_id, round_num, strategy, primary_verdict,
                vendor_email, vendor_slack_channel, portal_url, po_data, step_idx
            )

        # Standard plan based on suggested_action
        suggested_action = primary_verdict.suggested_action

        if suggested_action == "counter_offer":
            steps.extend(self._build_counter_offer_steps(
                session_id, round_num, primary_verdict, strategy,
                vendor_email, vendor_slack_channel, step_idx
            ))
        elif suggested_action == "escalate":
            steps.extend(self._build_escalation_steps(
                session_id, round_num, primary_verdict,
                vendor_slack_channel, step_idx
            ))
        elif suggested_action == "request_clarification":
            steps.extend(self._build_clarification_steps(
                session_id, round_num, primary_verdict,
                vendor_email, step_idx
            ))
        else:  # accept
            steps.extend(self._build_acceptance_steps(
                session_id, round_num, po_data, portal_url, step_idx
            ))

        # Always add checkpoint at end
        steps.append(ActionStep(
            action_type="checkpoint",
            tool="orchestrator",
            method="create_checkpoint",
            params={"session_id": session_id, "round_num": round_num},
            depends_on=[len(steps) - 1] if steps else [],
        ))

        metadata = {
            "primary_action": suggested_action,
            "violation_count": len(violations),
            "review_count": len(needs_review),
            "escalated": strategy is not None,
        }

        return ActionPlan(steps=steps, session_id=session_id, round_num=round_num, metadata=metadata)

    def _create_escalated_plan(
        self,
        session_id: int,
        round_num: int,
        strategy: EscalationStrategy,
        primary_verdict: VerdictResult,
        vendor_email: str | None,
        vendor_slack_channel: str | None,
        portal_url: str | None,
        po_data: dict[str, Any] | None,
        start_idx: int,
    ) -> ActionPlan:
        """Create plan for escalated cases using Tier 3 strategy."""
        steps = []

        # 1. Send counter-offer email to vendor
        if vendor_email and strategy.counter_offer.get("terms"):
            steps.append(ActionStep(
                action_type="email",
                tool="email_tool",
                method="send_counter_offer",
                params={
                    "to": vendor_email,
                    "vendor_name": "Vendor",  # Would be from session
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "original_terms": {},  # Would be from extraction
                    "counter_terms": strategy.counter_offer["terms"],
                    "rationale": strategy.counter_offer.get("rationale", ""),
                    "deadline_date": "2027-01-31",  # Would be calculated
                },
            ))

        # 2. Post approval card to Slack
        if vendor_slack_channel:
            steps.append(ActionStep(
                action_type="slack",
                tool="slack_tool",
                method="post_approval_card",
                params={
                    "channel": vendor_slack_channel,
                    "vendor_name": "Vendor",
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "total_value": 10000,  # Would be from extraction
                    "round_num": round_num,
                    "verdicts": [],  # Would be populated
                    "recommended_action": "counter_offer",
                    "approval_id": f"esc_{session_id}_{round_num}",
                },
            ))

        # 3. Wait for approval (handled by callback)
        # 4. On approval, submit PO
        if portal_url and po_data:
            steps.append(ActionStep(
                action_type="browser",
                tool="browser_tool",
                method="submit_po",
                params={
                    "portal_url": portal_url,
                    "po_data": po_data,
                },
                depends_on=[len(steps)],  # Depends on approval
            ))

        # Checkpoint
        steps.append(ActionStep(
            action_type="checkpoint",
            tool="orchestrator",
            method="create_checkpoint",
            params={"session_id": session_id, "round_num": round_num},
            depends_on=[len(steps) - 1] if steps else [],
        ))

        return ActionPlan(steps=steps, session_id=session_id, round_num=round_num, metadata={
            "escalated": True,
            "strategy_approach": strategy.approach,
        })

    def _build_counter_offer_steps(
        self,
        session_id: int,
        round_num: int,
        verdict: VerdictResult,
        strategy: EscalationStrategy | None,
        vendor_email: str | None,
        vendor_slack_channel: str | None,
        start_idx: int,
    ) -> list[ActionStep]:
        """Build steps for counter-offer flow."""
        steps = []

        # Email counter-offer
        if vendor_email and verdict.counter_terms:
            steps.append(ActionStep(
                action_type="email",
                tool="email_tool",
                method="send_counter_offer",
                params={
                    "to": vendor_email,
                    "vendor_name": "Vendor",
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "original_terms": {},
                    "counter_terms": verdict.counter_terms,
                    "rationale": f"Violation: {verdict.violation_details}",
                    "deadline_date": "2027-01-31",
                },
            ))

        # Slack approval card
        if vendor_slack_channel:
            steps.append(ActionStep(
                action_type="slack",
                tool="slack_tool",
                method="post_approval_card",
                params={
                    "channel": vendor_slack_channel,
                    "vendor_name": "Vendor",
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "total_value": 10000,
                    "round_num": round_num,
                    "verdicts": [{"clause_id": verdict.clause_id, "status": verdict.status, "severity": verdict.severity}],
                    "recommended_action": "counter_offer",
                    "approval_id": f"co_{session_id}_{round_num}",
                },
            ))

        return steps

    def _build_escalation_steps(
        self,
        session_id: int,
        round_num: int,
        verdict: VerdictResult,
        vendor_slack_channel: str | None,
        start_idx: int,
    ) -> list[ActionStep]:
        """Build steps for escalation flow."""
        steps = []

        if vendor_slack_channel:
            steps.append(ActionStep(
                action_type="slack",
                tool="slack_tool",
                method="post_approval_card",
                params={
                    "channel": vendor_slack_channel,
                    "vendor_name": "Vendor",
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "total_value": 10000,
                    "round_num": round_num,
                    "verdicts": [{"clause_id": verdict.clause_id, "status": verdict.status, "severity": verdict.severity}],
                    "recommended_action": "escalate",
                    "approval_id": f"esc_{session_id}_{round_num}",
                },
            ))

        return steps

    def _build_clarification_steps(
        self,
        session_id: int,
        round_num: int,
        verdict: VerdictResult,
        vendor_email: str | None,
        start_idx: int,
    ) -> list[ActionStep]:
        """Build steps for clarification request."""
        steps = []

        if vendor_email:
            steps.append(ActionStep(
                action_type="email",
                tool="email_tool",
                method="send_counter_offer",  # Reuse for clarification
                params={
                    "to": vendor_email,
                    "vendor_name": "Vendor",
                    "doc_type": "Quote",
                    "doc_number": "DOC-001",
                    "original_terms": {},
                    "counter_terms": {"clarification_needed": verdict.violation_details},
                    "rationale": "Please clarify the following clause for compliance review.",
                    "deadline_date": "2027-01-31",
                },
            ))

        return steps

    def _build_acceptance_steps(
        self,
        session_id: int,
        round_num: int,
        po_data: dict[str, Any] | None,
        portal_url: str | None,
        start_idx: int,
    ) -> list[ActionStep]:
        """Build steps for acceptance (submit PO)."""
        steps = []

        if portal_url and po_data:
            steps.append(ActionStep(
                action_type="browser",
                tool="browser_tool",
                method="submit_po",
                params={
                    "portal_url": portal_url,
                    "po_data": po_data,
                },
            ))

        return steps

    def _severity_score(self, verdict: VerdictResult) -> int:
        """Score verdict by severity for prioritization."""
        severity_scores = {"low": 1, "medium": 2, "high": 3, "critical": 4}
        status_scores = {"violation": 10, "needs_review": 5, "compliant": 0}
        return status_scores.get(verdict.status, 0) + severity_scores.get(verdict.severity, 0)


# Convenience function
def create_action_plan(
    session_id: int,
    round_num: int,
    verdicts: list[VerdictResult],
    strategy: EscalationStrategy | None = None,
    **kwargs,
) -> ActionPlan:
    """Convenience function for creating action plan."""
    planner = ActionPlanner()
    return planner.create_plan(session_id, round_num, verdicts, strategy, **kwargs)