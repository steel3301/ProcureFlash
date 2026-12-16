"""Audit trail exporter for compliance ledger."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import structlog
from jinja2 import Environment, BaseLoader

from procureflash.config import get_settings, StorageConfig
from procureflash.memory.models import ActionLog, ActionType, NegotiationSession, NegotiationRound

logger = structlog.get_logger(__name__)


@dataclass
class ExportResult:
    """Result of audit export."""
    success: bool
    file_path: str
    format: str
    size_bytes: int
    rounds_included: int
    latency_ms: float
    error: Optional[str] = None


class AuditExporter:
    """
    Exports complete audit trail with latency metrics.
    Formats: JSONL (structured), PDF (human-readable).
    """

    def __init__(self, storage: StorageConfig | None = None):
        self.storage = storage or get_settings().storage
        self._templates = self._load_templates()

    def _load_templates(self) -> dict[str, Any]:
        """Load Jinja2 templates for PDF export."""
        env = Environment(loader=BaseLoader())

        templates = {
            "pdf_report": env.from_string("""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>ProcureFlash Audit Report - Session {{ session.id }}</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 40px; line-height: 1.6; }
        h1 { color: #1a1a2e; border-bottom: 2px solid #16213e; padding-bottom: 10px; }
        h2 { color: #16213e; margin-top: 30px; }
        .meta { background: #f5f5f5; padding: 15px; border-radius: 5px; margin: 20px 0; }
        .meta-row { display: flex; margin: 8px 0; }
        .meta-label { font-weight: bold; width: 200px; }
        .verdict-compliant { color: #28a745; }
        .verdict-violation { color: #dc3545; }
        .verdict-needs_review { color: #ffc107; }
        .round { border: 1px solid #ddd; border-radius: 5px; padding: 15px; margin: 20px 0; }
        .round-header { background: #f8f9fa; padding: 10px; margin: -15px -15px 15px -15px; border-radius: 5px 5px 0 0; }
        .action { background: #fff; border-left: 3px solid #007bff; padding: 10px; margin: 10px 0; font-size: 0.9em; }
        .action-failed { border-left-color: #dc3545; }
        .latency { font-family: monospace; color: #6c757d; }
        table { width: 100%; border-collapse: collapse; margin: 15px 0; }
        th, td { padding: 8px; text-align: left; border-bottom: 1px solid #eee; }
        th { background: #f8f9fa; }
        .footer { margin-top: 40px; padding-top: 20px; border-top: 1px solid #eee; color: #6c757d; font-size: 0.85em; }
    </style>
</head>
<body>
    <h1>ProcureFlash Audit Report</h1>
    <div class="meta">
        <div class="meta-row"><span class="meta-label">Session ID:</span><span>{{ session.id }}</span></div>
        <div class="meta-row"><span class="meta-label">Vendor:</span><span>{{ session.vendor_name }} ({{ session.vendor_id }})</span></div>
        <div class="meta-row"><span class="meta-label">Status:</span><span>{{ session.status }}</span></div>
        <div class="meta-row"><span class="meta-label">Rounds:</span><span>{{ session.current_round }}</span></div>
        <div class="meta-row"><span class="meta-label">Generated:</span><span>{{ generated_at }}</span></div>
        <div class="meta-row"><span class="meta-label">Total Latency:</span><span>{{ total_latency_ms }}ms</span></div>
    </div>

    <h2>Round Details</h2>
    {% for round in rounds %}
    <div class="round">
        <div class="round-header"><strong>Round {{ round.round_num }}</strong> — {{ round.actions|length }} actions — {{ round.total_latency_ms }}ms total</div>

        <table>
            <thead>
                <tr><th>Action</th><th>Status</th><th>Latency</th><th>Details</th></tr>
            </thead>
            <tbody>
            {% for action in round.actions %}
                <tr class="{% if not action.success %}action-failed{% endif %}">
                    <td>{{ action.action_type }}</td>
                    <td>{% if action.success %}✅ Success{% else %}❌ Failed{% endif %}</td>
                    <td class="latency">{{ action.latency_ms }}ms</td>
                    <td>
                        {% if action.error %}<span class="verdict-violation">Error: {{ action.error }}</span>{% endif %}
                        {% if action.result %}
                            {% if action.action_type == 'verdict' %}
                                Clause: {{ action.result.clause_id or 'N/A' }}, Status: {{ action.result.status or 'N/A' }}
                            {% elif action.action_type == 'extraction' %}
                                Doc: {{ action.result.doc_type or 'N/A' }}, Clauses: {{ action.result.clauses|length if action.result.clauses else 0 }}
                            {% elif action.action_type == 'browser_action' %}
                                {{ action.result.action or 'N/A' }}: {{ action.result.result.success|string }}
                            {% else %}
                                {{ action.result|tojson }}
                            {% endif %}
                        {% endif %}
                    </td>
                </tr>
            {% endfor %}
            </tbody>
        </table>
    </div>
    {% endfor %}

    <h2>Latency Summary</h2>
    <table>
        <thead><tr><th>Stage</th><th>Total (ms)</th><th>Avg per Round (ms)</th></tr></thead>
        <tbody>
            <tr><td>Extraction</td><td>{{ sum_extraction_ms }}</td><td>{{ avg_extraction_ms }}</td></tr>
            <tr><td>Retrieval</td><td>{{ sum_retrieval_ms }}</td><td>{{ avg_retrieval_ms }}</td></tr>
            <tr><td>Verdict</td><td>{{ sum_verdict_ms }}</td><td>{{ avg_verdict_ms }}</td></tr>
            <tr><td>Action</td><td>{{ sum_action_ms }}</td><td>{{ avg_action_ms }}</td></tr>
            <tr><td><strong>Total</strong></td><td><strong>{{ total_latency_ms }}</strong></td><td><strong>{{ avg_total_ms }}</strong></td></tr>
        </tbody>
    </table>

    <h2>Clause Memory Hits</h2>
    {% if clause_hits %}
    <ul>
    {% for hit in clause_hits %}
        <li>{{ hit.clause_id }}: {{ hit.vendor_id }} — {{ hit.count }} occurrences, last seen {{ hit.last_seen }}</li>
    {% endfor %}
    </ul>
    {% else %}
    <p>No cross-session clause memory hits recorded.</p>
    {% endif %}

    <div class="footer">
        Generated by ProcureFlash (VouchFlow) — Autonomous Procurement & Vendor Compliance Auditor<br>
        Moss Inference Hackathon — Long-Horizon Agents Track
    </div>
</body>
</html>
"""),
        }

        return templates

    async def export_jsonl(
        self,
        session: NegotiationSession,
        rounds: list[NegotiationRound],
        actions: list[ActionLog],
        clause_hits: list[dict[str, Any]] | None = None,
    ) -> ExportResult:
        """Export audit trail as JSONL."""
        start = time.perf_counter()

        export_dir = Path(self.storage.export_dir)
        export_dir.mkdir(parents=True, exist_ok=True)

        timestamp = int(time.time())
        filename = f"audit_{session.id}_{timestamp}.jsonl"
        filepath = export_dir / filename

        try:
            with open(filepath, "w") as f:
                # Session header
                f.write(json.dumps({
                    "type": "session",
                    "session_id": session.id,
                    "vendor_id": session.vendor_id,
                    "vendor_name": session.vendor_name,
                    "status": session.status.value,
                    "current_round": session.current_round,
                    "created_at": session.created_at.isoformat(),
                    "metadata": session.metadata,
                }) + "\n")

                # Rounds and actions
                for round_obj in rounds:
                    round_actions = [a for a in actions if a.round_num == round_obj.round_num]

                    f.write(json.dumps({
                        "type": "round",
                        "round_num": round_obj.round_num,
                        "state_snapshot": round_obj.state_snapshot,
                        "latencies": {
                            "total_ms": round_obj.total_latency_ms,
                            "extraction_ms": round_obj.extraction_latency_ms,
                            "retrieval_ms": round_obj.retrieval_latency_ms,
                            "verdict_ms": round_obj.verdict_latency_ms,
                            "action_ms": round_obj.action_latency_ms,
                        },
                        "actions": [
                            {
                                "action_id": a.id,
                                "action_type": a.action_type.value,
                                "payload": a.payload,
                                "result": a.result,
                                "latency_ms": a.latency_ms,
                                "success": a.success,
                                "error": a.error,
                                "timestamp": a.timestamp.isoformat(),
                            }
                            for a in round_actions
                        ],
                    }) + "\n")

                # Clause memory hits
                if clause_hits:
                    f.write(json.dumps({
                        "type": "clause_memory",
                        "hits": clause_hits,
                    }) + "\n")

            size = filepath.stat().st_size
            latency = (time.perf_counter() - start) * 1000

            logger.info("audit_jsonl_exported", file=str(filepath), size=size, latency_ms=latency)

            return ExportResult(
                success=True,
                file_path=str(filepath),
                format="jsonl",
                size_bytes=size,
                rounds_included=len(rounds),
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("audit_jsonl_export_failed", latency_ms=latency, error=str(e))
            return ExportResult(
                success=False,
                file_path=str(filepath),
                format="jsonl",
                size_bytes=0,
                rounds_included=0,
                latency_ms=latency,
                error=str(e),
            )

    async def export_pdf(
        self,
        session: NegotiationSession,
        rounds: list[NegotiationRound],
        actions: list[ActionLog],
        clause_hits: list[dict[str, Any]] | None = None,
    ) -> ExportResult:
        """Export audit trail as PDF."""
        start = time.perf_counter()

        export_dir = Path(self.storage.export_dir)
        export_dir.mkdir(parents=True, exist_ok=True)

        timestamp = int(time.time())
        filename = f"audit_{session.id}_{timestamp}.pdf"
        filepath = export_dir / filename

        try:
            # Calculate latency summaries
            sum_extraction = sum(r.extraction_latency_ms for r in rounds)
            sum_retrieval = sum(r.retrieval_latency_ms for r in rounds)
            sum_verdict = sum(r.verdict_latency_ms for r in rounds)
            sum_action = sum(r.action_latency_ms for r in rounds)
            total_latency = sum(r.total_latency_ms for r in rounds)
            round_count = len(rounds) or 1

            # Render HTML
            html = self._templates["pdf_report"].render(
                session=session,
                rounds=[
                    {
                        "round_num": r.round_num,
                        "total_latency_ms": r.total_latency_ms,
                        "actions": [
                            {
                                "action_id": a.id,
                                "action_type": a.action_type.value,
                                "payload": a.payload,
                                "result": a.result,
                                "latency_ms": a.latency_ms,
                                "success": a.success,
                                "error": a.error,
                            }
                            for a in actions if a.round_num == r.round_num
                        ],
                    }
                    for r in rounds
                ],
                generated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                total_latency_ms=total_latency,
                sum_extraction_ms=sum_extraction,
                sum_retrieval_ms=sum_retrieval,
                sum_verdict_ms=sum_verdict,
                sum_action_ms=sum_action,
                avg_extraction_ms=sum_extraction // round_count,
                avg_retrieval_ms=sum_retrieval // round_count,
                avg_verdict_ms=sum_verdict // round_count,
                avg_action_ms=sum_action // round_count,
                avg_total_ms=total_latency // round_count,
                clause_hits=clause_hits or [],
            )

            # Convert to PDF
            try:
                from weasyprint import HTML
                HTML(string=html).write_pdf(str(filepath))
            except ImportError:
                # Fallback: save as HTML
                html_path = filepath.with_suffix(".html")
                with open(html_path, "w") as f:
                    f.write(html)
                filepath = html_path

            size = filepath.stat().st_size
            latency = (time.perf_counter() - start) * 1000

            logger.info("audit_pdf_exported", file=str(filepath), size=size, latency_ms=latency)

            return ExportResult(
                success=True,
                file_path=str(filepath),
                format="pdf",
                size_bytes=size,
                rounds_included=len(rounds),
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("audit_pdf_export_failed", latency_ms=latency, error=str(e))
            return ExportResult(
                success=False,
                file_path=str(filepath),
                format="pdf",
                size_bytes=0,
                rounds_included=0,
                latency_ms=latency,
                error=str(e),
            )

    async def export_both(
        self,
        session: NegotiationSession,
        rounds: list[NegotiationRound],
        actions: list[ActionLog],
        clause_hits: list[dict[str, Any]] | None = None,
    ) -> list[ExportResult]:
        """Export both JSONL and PDF."""
        jsonl_result = await self.export_jsonl(session, rounds, actions, clause_hits)
        pdf_result = await self.export_pdf(session, rounds, actions, clause_hits)
        return [jsonl_result, pdf_result]


# Global instance
_audit_exporter: AuditExporter | None = None


def get_audit_exporter() -> AuditExporter:
    """Get or create global audit exporter."""
    global _audit_exporter
    if _audit_exporter is None:
        _audit_exporter = AuditExporter()
    return _audit_exporter