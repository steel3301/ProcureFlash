"""Action executor - runs action plans with retry and compensation."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import structlog

from procureflash.orchestrator.planner import ActionPlan, ActionStep
from procureflash.action.email import get_email_tool
from procureflash.action.slack import get_slack_tool
from procureflash.action.browser import get_browser_tool

logger = structlog.get_logger(__name__)


@dataclass
class ExecutionResult:
    """Result of plan execution."""
    success: bool
    completed_steps: int
    total_steps: int
    step_results: list[dict[str, Any]]
    total_latency_ms: float
    error: Optional[str] = None
    compensations_executed: list[str] = field(default_factory=list)


class ActionExecutor:
    """
    Executes action plans with retry logic and compensation on failure.
    """

    def __init__(self):
        self._tools = {}

    def _get_tool(self, tool_name: str):
        """Lazy load tools."""
        if tool_name not in self._tools:
            if tool_name == "email_tool":
                self._tools[tool_name] = get_email_tool()
            elif tool_name == "slack_tool":
                self._tools[tool_name] = get_slack_tool()
            elif tool_name == "browser_tool":
                self._tools[tool_name] = get_browser_tool()
            elif tool_name == "orchestrator":
                self._tools[tool_name] = self  # Self-reference for checkpoint
        return self._tools.get(tool_name)

    async def execute(
        self,
        plan: ActionPlan,
        step_callback: Callable[[int, dict[str, Any]], None] | None = None,
    ) -> ExecutionResult:
        """
        Execute action plan with dependency resolution and retries.

        Args:
            plan: ActionPlan to execute
            step_callback: Optional callback(step_index, result) for progress

        Returns:
            ExecutionResult with all step results
        """
        start = time.perf_counter()
        step_results = []
        completed = set()
        compensations = []

        # Build dependency graph
        step_deps = {i: set(step.depends_on or []) for i, step in enumerate(plan.steps)}

        while len(completed) < len(plan.steps):
            # Find ready steps (dependencies met, not completed)
            ready = [
                i for i in range(len(plan.steps))
                if i not in completed and step_deps[i].issubset(completed)
            ]

            if not ready:
                # Circular dependency or all blocked
                remaining = set(range(len(plan.steps))) - completed
                error = f"Deadlock: steps {remaining} have unmet dependencies"
                logger.error("execution_deadlock", remaining=list(remaining))
                return ExecutionResult(
                    success=False,
                    completed_steps=len(completed),
                    total_steps=len(plan.steps),
                    step_results=step_results,
                    total_latency_ms=(time.perf_counter() - start) * 1000,
                    error=error,
                    compensations_executed=compensations,
                )

            # Execute ready steps in parallel
            tasks = []
            for step_idx in ready:
                step = plan.steps[step_idx]
                tasks.append(self._execute_step_with_retry(step, step_idx, plan))

            results = await asyncio.gather(*tasks, return_exceptions=True)

            for step_idx, result in zip(ready, results):
                if isinstance(result, Exception):
                    step_result = {
                        "step_index": step_idx,
                        "action_type": plan.steps[step_idx].action_type,
                        "success": False,
                        "error": str(result),
                        "latency_ms": 0,
                    }
                    step_results.append(step_result)

                    # Execute compensations for completed steps
                    await self._run_compensations(plan, completed, compensations)

                    return ExecutionResult(
                        success=False,
                        completed_steps=len(completed),
                        total_steps=len(plan.steps),
                        step_results=step_results,
                        total_latency_ms=(time.perf_counter() - start) * 1000,
                        error=f"Step {step_idx} failed: {result}",
                        compensations_executed=compensations,
                    )

                step_results.append(result)
                completed.add(step_idx)

                if step_callback:
                    step_callback(step_idx, result)

        total_latency = (time.perf_counter() - start) * 1000
        all_success = all(r.get("success", False) for r in step_results)

        logger.info("execution_complete",
                   plan_steps=len(plan.steps),
                   success=all_success,
                   total_latency_ms=total_latency)

        return ExecutionResult(
            success=all_success,
            completed_steps=len(completed),
            total_steps=len(plan.steps),
            step_results=step_results,
            total_latency_ms=total_latency,
            compensations_executed=compensations,
        )

    async def _execute_step_with_retry(
        self,
        step: ActionStep,
        step_idx: int,
        plan: ActionPlan,
    ) -> dict[str, Any]:
        """Execute single step with retry logic."""
        last_error = None

        for attempt in range(1, step.retry_count + 1):
            step_start = time.perf_counter()

            try:
                result = await self._execute_step(step, plan)
                latency = (time.perf_counter() - step_start) * 1000

                result["step_index"] = step_idx
                result["attempt"] = attempt
                result["latency_ms"] = latency

                if result.get("success", False):
                    logger.debug("step_success", step=step_idx, action=step.action_type, latency_ms=latency)
                    return result

                last_error = result.get("error", "Unknown error")
                logger.warning("step_retry", step=step_idx, attempt=attempt, error=last_error)

            except Exception as e:
                latency = (time.perf_counter() - step_start) * 1000
                last_error = str(e)
                logger.warning("step_exception", step=step_idx, attempt=attempt, error=last_error)

            # Wait before retry (exponential backoff)
            if attempt < step.retry_count:
                await asyncio.sleep(min(2 ** attempt, 10))

        # All retries failed
        return {
            "step_index": step_idx,
            "action_type": step.action_type,
            "success": False,
            "error": f"Failed after {step.retry_count} attempts: {last_error}",
            "latency_ms": 0,
            "attempts": step.retry_count,
        }

    async def _execute_step(self, step: ActionStep, plan: ActionPlan) -> dict[str, Any]:
        """Execute a single action step."""
        tool = self._get_tool(step.tool)
        if not tool:
            return {"success": False, "error": f"Tool {step.tool} not found"}

        method = getattr(tool, step.method, None)
        if not method:
            return {"success": False, "error": f"Method {step.method} not found on {step.tool}"}

        # Special handling for orchestrator methods
        if step.tool == "orchestrator":
            if step.method == "create_checkpoint":
                # This is handled by the API layer
                return {"success": True, "action": "checkpoint", "result": "deferred"}

        # Execute tool method
        return await method(**step.params)

    async def _run_compensations(
        self,
        plan: ActionPlan,
        completed_steps: set[int],
        compensations: list[str],
    ) -> None:
        """Run compensating actions for completed steps (in reverse order)."""
        # In production, this would execute rollback actions
        # For now, just log
        for step_idx in reversed(sorted(completed_steps)):
            step = plan.steps[step_idx]
            compensation = f"Compensate: {step.action_type} ({step.method})"
            compensations.append(compensation)
            logger.info("compensation_logged", step=step_idx, compensation=compensation)


# Convenience function
async def execute_plan(
    plan: ActionPlan,
    step_callback: Callable[[int, dict[str, Any]], None] | None = None,
) -> ExecutionResult:
    """Convenience function for executing action plan."""
    executor = ActionExecutor()
    return await executor.execute(plan, step_callback)