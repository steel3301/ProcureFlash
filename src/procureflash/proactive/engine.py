"""Proactive monitoring engine for background alerts."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

import structlog

from procureflash.memory.models import ClauseMemory, NegotiationSession
from procureflash.retrieval.qdrant_client import get_qdrant_client
from procureflash.moss_client import get_moss_client
from procureflash.config import get_settings

logger = structlog.get_logger(__name__)


@dataclass
class Alert:
    """Proactive alert."""
    alert_id: str
    alert_type: str  # price_drift, sla_breach, policy_change, vendor_risk
    severity: str  # info, warning, critical
    vendor_id: str
    message: str
    details: dict[str, Any]
    created_at: datetime = field(default_factory=datetime.utcnow)
    acknowledged: bool = False


@dataclass
class MonitoringRule:
    """Rule for proactive monitoring."""
    rule_id: str
    name: str
    alert_type: str
    condition: Callable[[dict[str, Any]], bool]
    severity: str
    cooldown_hours: int = 24
    enabled: bool = True


class ProactiveEngine:
    """
    Background monitoring engine for proactive alerts.
    Monitors: price drift, SLA breaches, policy changes, vendor risk.
    """

    def __init__(self):
        self.settings = get_settings()
        self._rules: list[MonitoringRule] = []
        self._alerts: list[Alert] = []
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._last_check: dict[str, datetime] = {}
        self._callbacks: list[Callable[[Alert], None]] = []

    def add_rule(self, rule: MonitoringRule) -> None:
        """Add monitoring rule."""
        self._rules.append(rule)
        logger.info("monitoring_rule_added", rule_id=rule.rule_id, name=rule.name)

    def add_callback(self, callback: Callable[[Alert], None]) -> None:
        """Add alert callback."""
        self._callbacks.append(callback)

    async def start(self, interval_seconds: int = 300) -> None:
        """Start proactive monitoring."""
        if self._running:
            return

        self._running = True
        self._task = asyncio.create_task(self._monitor_loop(interval_seconds))
        logger.info("proactive_engine_started", interval_seconds=interval_seconds)

    async def stop(self) -> None:
        """Stop proactive monitoring."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("proactive_engine_stopped")

    async def _monitor_loop(self, interval_seconds: int) -> None:
        """Main monitoring loop."""
        while self._running:
            try:
                await self._run_checks()
            except Exception as e:
                logger.error("monitor_check_failed", error=str(e))

            await asyncio.sleep(interval_seconds)

    async def _run_checks(self) -> None:
        """Run all enabled monitoring rules."""
        for rule in self._rules:
            if not rule.enabled:
                continue

            # Check cooldown
            last = self._last_check.get(rule.rule_id)
            if last and datetime.utcnow() - last < timedelta(hours=rule.cooldown_hours):
                continue

            try:
                await self._check_rule(rule)
                self._last_check[rule.rule_id] = datetime.utcnow()
            except Exception as e:
                logger.error("rule_check_failed", rule_id=rule.rule_id, error=str(e))

    async def _check_rule(self, rule: MonitoringRule) -> None:
        """Check a specific monitoring rule."""
        # Get all active vendors from memory
        # In production, this would query the database
        vendors = await self._get_active_vendors()

        for vendor in vendors:
            try:
                context = await self._build_vendor_context(vendor)
                if rule.condition(context):
                    alert = Alert(
                        alert_id=f"{rule.rule_id}_{vendor}_{int(time.time())}",
                        alert_type=rule.alert_type,
                        severity=rule.severity,
                        vendor_id=vendor,
                        message=f"{rule.name} triggered for {vendor}",
                        details=context,
                    )
                    await self._emit_alert(alert)
            except Exception as e:
                logger.error("vendor_check_failed", vendor=vendor, error=str(e))

    async def _get_active_vendors(self) -> list[str]:
        """Get list of active vendors."""
        # In production, query database for vendors with active sessions
        return ["VEND-001", "VEND-002", "VEND-003"]

    async def _build_vendor_context(self, vendor_id: str) -> dict[str, Any]:
        """Build context for vendor monitoring."""
        moss = await get_moss_client()
        qdrant = await get_qdrant_client()

        # Get recent vendor history
        history_results = await qdrant.hybrid_search(
            collection="vendor_history",
            query_text=vendor_id,
            query_vector=await moss.embed_text(vendor_id),
            dense_top_k=10,
        )

        # Get clause memory for vendor
        # In production, query ClauseMemory table

        return {
            "vendor_id": vendor_id,
            "recent_history_count": len(history_results),
            "last_checked": datetime.utcnow().isoformat(),
        }

    async def _emit_alert(self, alert: Alert) -> None:
        """Emit alert to callbacks."""
        self._alerts.append(alert)
        logger.warning("proactive_alert", 
                      alert_id=alert.alert_id,
                      type=alert.alert_type,
                      severity=alert.severity,
                      vendor=alert.vendor_id)

        for callback in self._callbacks:
            try:
                callback(alert)
            except Exception as e:
                logger.error("alert_callback_failed", error=str(e))

    def get_alerts(self, unacknowledged_only: bool = False) -> list[Alert]:
        """Get alerts."""
        alerts = self._alerts
        if unacknowledged_only:
            alerts = [a for a in alerts if not a.acknowledged]
        return sorted(alerts, key=lambda a: a.created_at, reverse=True)

    def acknowledge_alert(self, alert_id: str) -> bool:
        """Acknowledge alert."""
        for alert in self._alerts:
            if alert.alert_id == alert_id:
                alert.acknowledged = True
                return True
        return False


# Default monitoring rules
def create_default_rules() -> list[MonitoringRule]:
    """Create default monitoring rules."""
    return [
        MonitoringRule(
            rule_id="price_drift_check",
            name="Price Drift Detection",
            alert_type="price_drift",
            condition=lambda ctx: ctx.get("recent_history_count", 0) > 5,  # Simplified
            severity="warning",
            cooldown_hours=6,
        ),
        MonitoringRule(
            rule_id="sla_breach_check",
            name="SLA Breach Detection",
            alert_type="sla_breach",
            condition=lambda ctx: ctx.get("recent_history_count", 0) > 3,
            severity="critical",
            cooldown_hours=1,
        ),
        MonitoringRule(
            rule_id="vendor_risk_check",
            name="Vendor Risk Assessment",
            alert_type="vendor_risk",
            condition=lambda ctx: ctx.get("recent_history_count", 0) > 10,
            severity="warning",
            cooldown_hours=24,
        ),
    ]


# Global instance
_proactive_engine: ProactiveEngine | None = None


def get_proactive_engine() -> ProactiveEngine:
    """Get or create global proactive engine."""
    global _proactive_engine
    if _proactive_engine is None:
        _proactive_engine = ProactiveEngine()
        for rule in create_default_rules():
            _proactive_engine.add_rule(rule)
    return _proactive_engine


async def start_proactive_monitoring(interval_seconds: int = 300) -> None:
    """Start proactive monitoring with default rules."""
    engine = get_proactive_engine()
    await engine.start(interval_seconds)


async def stop_proactive_monitoring() -> None:
    """Stop proactive monitoring."""
    global _proactive_engine
    if _proactive_engine:
        await _proactive_engine.stop()