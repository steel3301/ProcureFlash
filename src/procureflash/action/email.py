"""Email action tool for approval requests and counter-offers."""
from __future__ import annotations

import asyncio
import smtplib
import time
from dataclasses import dataclass
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Any, Optional

import structlog
from jinja2 import Environment, BaseLoader

from procureflash.config import get_settings, ActionConfig

logger = structlog.get_logger(__name__)


@dataclass
class EmailResult:
    """Result of email send operation."""
    success: bool
    message_id: Optional[str]
    recipient: str
    subject: str
    latency_ms: float
    error: Optional[str] = None


class EmailTool:
    """
    Email tool for sending approval requests and counter-offers.
    Uses SMTP with Jinja2 templates.
    """

    def __init__(self, config: ActionConfig | None = None):
        self.config = config or get_settings().action
        self._templates = self._load_templates()

    def _load_templates(self) -> dict[str, Any]:
        """Load Jinja2 email templates."""
        env = Environment(loader=BaseLoader())

        templates = {
            "approval_request": env.from_string("""
Subject: {{ subject }}

Dear {{ approver_name }},

A procurement action requires your approval:

**Vendor:** {{ vendor_name }}
**Document:** {{ doc_type }} #{{ doc_number }}
**Total Value:** ${{ "%.2f"|format(total_value) }}
**Round:** {{ round_num }}

**Compliance Summary:**
{% for verdict in verdicts %}
- Clause {{ verdict.clause_id }}: {{ verdict.status.upper() }} ({{ verdict.severity }})
  {% if verdict.violation_details %}  → {{ verdict.violation_details }}{% endif %}
{% endfor %}

**Recommended Action:** {{ recommended_action }}

Please review and respond:
- **Approve**: Reply "APPROVE" or click the approval link
- **Reject**: Reply "REJECT" with reason
- **Modify**: Reply "MODIFY" with changes

Approval Link: {{ approval_link }}

This request expires in {{ expiry_hours }} hours.

---
ProcureFlash (VouchFlow) - Autonomous Procurement Auditor
"""),
            "counter_offer": env.from_string("""
Subject: Counter-Offer for {{ vendor_name }} - {{ doc_type }} #{{ doc_number }}

Dear {{ vendor_contact }},

Thank you for your {{ doc_type }} #{{ doc_number }}. After review, we propose the following counter-offer:

**Original Terms:**
{% for term, value in original_terms.items() %}
- {{ term }}: {{ value }}
{% endfor %}

**Counter Terms:**
{% for term, value in counter_terms.items() %}
- {{ term }}: {{ value }}
{% endfor %}

**Rationale:**
{{ rationale }}

We believe these terms are fair and align with our procurement policies. Please confirm acceptance by {{ deadline_date }}.

Best regards,
{{ buyer_name }}
Procurement Team
{{ company_name }}
"""),
            "po_confirmation": env.from_string("""
Subject: Purchase Order Confirmed - PO #{{ po_number }}

Dear {{ vendor_contact }},

Your counter-offer has been accepted. Purchase Order **PO #{{ po_number }}** has been created and submitted.

**Order Summary:**
- Vendor: {{ vendor_name }}
- Items: {{ item_count }} line items
- Total: ${{ "%.2f"|format(total_value) }}
- Delivery: {{ delivery_date }}
- Payment Terms: {{ payment_terms }}

The PO has been submitted to the vendor portal. You will receive a separate confirmation from the portal system.

Thank you for your cooperation.

Best regards,
{{ buyer_name }}
Procurement Team
{{ company_name }}
"""),
        }
        return templates

    async def send_approval_request(
        self,
        to: str,
        vendor_name: str,
        doc_type: str,
        doc_number: str,
        total_value: float,
        round_num: int,
        verdicts: list[dict[str, Any]],
        recommended_action: str,
        approval_link: str,
        approver_name: str = "Approver",
        expiry_hours: int = 24,
    ) -> EmailResult:
        """Send approval request email."""
        start = time.perf_counter()

        subject = f"Approval Required: {vendor_name} {doc_type} #{doc_number}"

        body = self._templates["approval_request"].render(
            subject=subject,
            approver_name=approver_name,
            vendor_name=vendor_name,
            doc_type=doc_type,
            doc_number=doc_number,
            total_value=total_value,
            round_num=round_num,
            verdicts=verdicts,
            recommended_action=recommended_action,
            approval_link=approval_link,
            expiry_hours=expiry_hours,
        )

        return await self._send_email(to, subject, body)

    async def send_counter_offer(
        self,
        to: str,
        vendor_name: str,
        vendor_contact: str,
        doc_type: str,
        doc_number: str,
        original_terms: dict[str, Any],
        counter_terms: dict[str, Any],
        rationale: str,
        deadline_date: str,
        buyer_name: str = "Procurement Team",
        company_name: str = "ProcureFlash Corp",
    ) -> EmailResult:
        """Send counter-offer email to vendor."""
        start = time.perf_counter()

        subject = f"Counter-Offer: {doc_type} #{doc_number} - {vendor_name}"

        body = self._templates["counter_offer"].render(
            vendor_name=vendor_name,
            vendor_contact=vendor_contact,
            doc_type=doc_type,
            doc_number=doc_number,
            original_terms=original_terms,
            counter_terms=counter_terms,
            rationale=rationale,
            deadline_date=deadline_date,
            buyer_name=buyer_name,
            company_name=company_name,
        )

        return await self._send_email(to, subject, body)

    async def send_po_confirmation(
        self,
        to: str,
        vendor_name: str,
        vendor_contact: str,
        po_number: str,
        item_count: int,
        total_value: float,
        delivery_date: str,
        payment_terms: str,
        buyer_name: str = "Procurement Team",
        company_name: str = "ProcureFlash Corp",
    ) -> EmailResult:
        """Send PO confirmation email."""
        start = time.perf_counter()

        subject = f"PO Confirmed: PO #{po_number} - {vendor_name}"

        body = self._templates["po_confirmation"].render(
            vendor_name=vendor_name,
            vendor_contact=vendor_contact,
            po_number=po_number,
            item_count=item_count,
            total_value=total_value,
            delivery_date=delivery_date,
            payment_terms=payment_terms,
            buyer_name=buyer_name,
            company_name=company_name,
        )

        return await self._send_email(to, subject, body)

    async def _send_email(self, to: str, subject: str, body: str) -> EmailResult:
        """Send email via SMTP."""
        start = time.perf_counter()

        try:
            msg = MIMEMultipart()
            msg["From"] = self.config.smtp_from
            msg["To"] = to
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain"))

            # Use thread pool for blocking SMTP call
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, self._smtp_send, msg)

            latency = (time.perf_counter() - start) * 1000
            logger.info("email_sent", to=to, subject=subject, latency_ms=latency)

            return EmailResult(
                success=True,
                message_id=f"<{time.time()}@procureflash.local>",
                recipient=to,
                subject=subject,
                latency_ms=latency,
            )

        except Exception as e:
            latency = (time.perf_counter() - start) * 1000
            logger.error("email_failed", to=to, subject=subject, latency_ms=latency, error=str(e))

            return EmailResult(
                success=False,
                message_id=None,
                recipient=to,
                subject=subject,
                latency_ms=latency,
                error=str(e),
            )

    def _smtp_send(self, msg: MIMEMultipart) -> None:
        """Blocking SMTP send."""
        with smtplib.SMTP(self.config.smtp_host, self.config.smtp_port) as server:
            if self.config.smtp_user and self.config.smtp_password:
                server.login(self.config.smtp_user, self.config.smtp_password)
            server.send_message(msg)


# Global instance
_email_tool: EmailTool | None = None


def get_email_tool() -> EmailTool:
    """Get or create global email tool."""
    global _email_tool
    if _email_tool is None:
        _email_tool = EmailTool()
    return _email_tool