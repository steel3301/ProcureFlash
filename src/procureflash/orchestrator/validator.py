"""Action validator - verifies action outcomes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class ValidationResult:
    """Result of action validation."""
    success: bool
    action_type: str
    expected: dict[str, Any]
    actual: dict[str, Any]
    discrepancies: list[str]
    latency_ms: float


class ActionValidator:
    """
    Validates action outcomes against expected results.
    """

    def __init__(self):
        self._validators = {
            "email": self._validate_email,
            "slack": self._validate_slack,
            "browser": self._validate_browser,
            "checkpoint": self._validate_checkpoint,
        }

    async def validate(
        self,
        action_type: str,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """
        Validate action outcome.

        Args:
            action_type: Type of action (email, slack, browser, checkpoint)
            expected: Expected result parameters
            actual: Actual result from execution

        Returns:
            ValidationResult with success status and discrepancies
        """
        import time
        start = time.perf_counter()

        validator = self._validators.get(action_type, self._validate_generic)
        result = await validator(expected, actual)

        latency = (time.perf_counter() - start) * 1000
        result.latency_ms = latency

        return result

    async def _validate_email(
        self,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """Validate email send result."""
        discrepancies = []

        if not actual.get("success"):
            discrepancies.append("Email send reported failure")

        if not actual.get("message_id"):
            discrepancies.append("No message ID returned")

        expected_recipient = expected.get("to")
        if expected_recipient and actual.get("recipient") != expected_recipient:
            discrepancies.append(f"Recipient mismatch: expected {expected_recipient}, got {actual.get('recipient')}")

        expected_subject = expected.get("subject")
        if expected_subject and actual.get("subject") != expected_subject:
            discrepancies.append(f"Subject mismatch")

        return ValidationResult(
            success=len(discrepancies) == 0 and actual.get("success", False),
            action_type="email",
            expected=expected,
            actual=actual,
            discrepancies=discrepancies,
            latency_ms=0,
        )

    async def _validate_slack(
        self,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """Validate Slack post result."""
        discrepancies = []

        if not actual.get("success"):
            discrepancies.append("Slack post reported failure")

        if not actual.get("ts"):
            discrepancies.append("No timestamp/message ID returned")

        expected_channel = expected.get("channel")
        if expected_channel and actual.get("channel") != expected_channel:
            discrepancies.append(f"Channel mismatch: expected {expected_channel}, got {actual.get('channel')}")

        return ValidationResult(
            success=len(discrepancies) == 0 and actual.get("success", False),
            action_type="slack",
            expected=expected,
            actual=actual,
            discrepancies=discrepancies,
            latency_ms=0,
        )

    async def _validate_browser(
        self,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """Validate browser action result."""
        discrepancies = []

        if not actual.get("success"):
            discrepancies.append("Browser action reported failure")

        action = expected.get("action")
        if action == "po_submit":
            if not actual.get("data", {}).get("confirmation"):
                discrepancies.append("No PO confirmation received")
            if not actual.get("data", {}).get("po_number"):
                discrepancies.append("No PO number in result")

        return ValidationResult(
            success=len(discrepancies) == 0 and actual.get("success", False),
            action_type="browser",
            expected=expected,
            actual=actual,
            discrepancies=discrepancies,
            latency_ms=0,
        )

    async def _validate_checkpoint(
        self,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """Validate checkpoint creation."""
        discrepancies = []

        if actual.get("result") != "deferred":
            discrepancies.append("Checkpoint not deferred to API layer")

        return ValidationResult(
            success=len(discrepancies) == 0,
            action_type="checkpoint",
            expected=expected,
            actual=actual,
            discrepancies=discrepancies,
            latency_ms=0,
        )

    async def _validate_generic(
        self,
        expected: dict[str, Any],
        actual: dict[str, Any],
    ) -> ValidationResult:
        """Generic validation for unknown action types."""
        return ValidationResult(
            success=actual.get("success", False),
            action_type="unknown",
            expected=expected,
            actual=actual,
            discrepancies=[],
            latency_ms=0,
        )

    async def validate_all(
        self,
        step_results: list[dict[str, Any]],
        plan_steps: list[Any],
    ) -> list[ValidationResult]:
        """Validate all step results."""
        results = []

        for i, (step_result, plan_step) in enumerate(zip(step_results, plan_steps)):
            expected = plan_step.params
            actual = step_result

            validation = await self.validate(plan_step.action_type, expected, actual)
            results.append(validation)

            if not validation.success:
                logger.warning("validation_failed", step=i, discrepancies=validation.discrepancies)

        return results


# Convenience function
async def validate_action(
    action_type: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> ValidationResult:
    """Convenience function for validating single action."""
    validator = ActionValidator()
    return await validator.validate(action_type, expected, actual)