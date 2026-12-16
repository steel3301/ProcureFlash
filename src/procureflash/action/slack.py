"""Slack action tool for approval cards and notifications."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import structlog

from procureflash.config import get_settings, ActionConfig

logger = structlog.get_logger(__name__)


@dataclass
class SlackResult:
    """Result of Slack operation."""
    success: bool
    channel: str
    ts: Optional[str]  # Timestamp/message ID
    latency_ms: float
    error: Optional[str] = None


class SlackTool:
    """
    Slack tool for posting approval cards and notifications.
    Uses Slack Bolt SDK or Web API.
    """

    def __init__(self, config: ActionConfig | None = None):
        self.config = config or get_settings().action
        self._client = None

    async def _get_client(self):
        """Lazy load Slack client."""
        if self._client is None:
            try:
                from slack_sdk.web.async_client import AsyncWebClient
                if self.config.slack_bot_token:
                    self._client = AsyncWebClient(token=self.config.slack_bot_token)
                else:
                    logger.warning("slack_bot_token not configured, using mock")
            except ImportError:
                logger.warning("slack_sdk not installed, using mock")
        return self._client

    async def post_approval_card(
        self,
        channel: str,
        vendor_name: str,
        doc_type: str,
        doc_number: str,
        total_value: float,
        round_num: int,
        verdicts: list[dict[str, Any]],
        recommended_action: str,
        approval_id: str,
        fallback_text: str | None = None,
    ) -> SlackResult:
        """
        Post interactive approval card to Slack channel.

        Args:
            channel: Slack channel ID or name
            vendor_name: Vendor name
            doc_type: Document type
            doc_number: Document number
            total_value: Total value
            round_num: Negotiation round
            verdicts: List of verdict summaries
            recommended_action: Recommended action
            approval_id: Unique approval ID for callback
            fallback_text: Fallback text for notifications

        Returns:
            SlackResult with success status and message timestamp
        """
        start = time.perf_counter()

        blocks = self._build_approval_blocks(
            vendor_name, doc_type, doc_number, total_value,
            round_num, verdicts, recommended_action, approval_id
        )

        client = await self._get_client()
        if client:
            try:
                response = await client.chat_postMessage(
                    channel=channel,
                    text=fallback_text or f"Approval required: {vendor_name} {doc_type} #{doc_number}",
                    blocks=blocks,
                )
                latency = (time.perf_counter() - start) * 1000
                logger.info("slack_approval_posted", channel=channel, ts=response["ts"], latency_ms=latency)
                return SlackResult(
                    success=True,
                    channel=channel,
                    ts=response["ts"],
                    latency_ms=latency,
                )
            except Exception as e:
                latency = (time.perf_counter() - start) * 1000
                logger.error("slack_post_failed", channel=channel, latency_ms=latency, error=str(e))
                return SlackResult(
                    success=False,
                    channel=channel,
                    ts=None,
                    latency_ms=latency,
                    error=str(e),
                )
        else:
            # Mock mode
            latency = (time.perf_counter() - start) * 1000
            logger.info("slack_mock_posted", channel=channel, latency_ms=latency)
            return SlackResult(
                success=True,
                channel=channel,
                ts=f"mock_{time.time()}",
                latency_ms=latency,
            )

    async def post_notification(
        self,
        channel: str,
        title: str,
        message: str,
        level: str = "info",  # info, warning, error
        fields: dict[str, str] | None = None,
    ) -> SlackResult:
        """Post notification to Slack channel."""
        start = time.perf_counter()

        color_map = {"info": "#36a64f", "warning": "#ff9900", "error": "#ff0000"}
        color = color_map.get(level, "#36a64f")

        blocks = [
            {
                "type": "header",
                "text": {"type": "plain_text", "text": title, "emoji": True}
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": message}
            }
        ]

        if fields:
            field_blocks = []
            for key, value in fields.items():
                field_blocks.append({"type": "mrkdwn", "text": f"*{key}*\n{value}"})
            blocks.append({"type": "section", "fields": field_blocks})

        blocks.append({
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": f"ProcureFlash • {time.strftime('%Y-%m-%d %H:%M:%S')}"}
            ]
        })

        client = await self._get_client()
        if client:
            try:
                response = await client.chat_postMessage(
                    channel=channel,
                    text=title,
                    blocks=blocks,
                )
                latency = (time.perf_counter() - start) * 1000
                return SlackResult(
                    success=True,
                    channel=channel,
                    ts=response["ts"],
                    latency_ms=latency,
                )
            except Exception as e:
                latency = (time.perf_counter() - start) * 1000
                return SlackResult(
                    success=False,
                    channel=channel,
                    ts=None,
                    latency_ms=latency,
                    error=str(e),
                )
        else:
            latency = (time.perf_counter() - start) * 1000
            return SlackResult(
                success=True,
                channel=channel,
                ts=f"mock_{time.time()}",
                latency_ms=latency,
            )

    def _build_approval_blocks(
        self,
        vendor_name: str,
        doc_type: str,
        doc_number: str,
        total_value: float,
        round_num: int,
        verdicts: list[dict[str, Any]],
        recommended_action: str,
        approval_id: str,
    ) -> list[dict[str, Any]]:
        """Build Slack Block Kit approval card."""
        # Verdict summary
        verdict_text = ""
        violation_count = 0
        for v in verdicts:
            status_emoji = {"compliant": "✅", "violation": "❌", "needs_review": "⚠️"}.get(v.get("status", ""), "❓")
            verdict_text += f"{status_emoji} *{v.get('clause_id', 'N/A')}* - {v.get('status', 'unknown').upper()} ({v.get('severity', 'low')})\n"
            if v.get("violation_details"):
                verdict_text += f"  → {v['violation_details']}\n"
            if v.get("status") == "violation":
                violation_count += 1

        action_emoji = {
            "accept": "✅ Accept",
            "counter_offer": "🔄 Counter-Offer",
            "escalate": "🚨 Escalate",
            "request_clarification": "❓ Clarify",
        }.get(recommended_action, recommended_action)

        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"📋 Approval Required: {vendor_name}",
                    "emoji": True
                }
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Document:*\n{doc_type} #{doc_number}"},
                    {"type": "mrkdwn", "text": f"*Round:*\n{round_num}"},
                    {"type": "mrkdwn", "text": f"*Total Value:*\n${total_value:,.2f}"},
                    {"type": "mrkdwn", "text": f"*Violations:*\n{violation_count}"},
                ]
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Compliance Verdicts:*\n{verdict_text}"}
            },
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": f"*Recommended Action:* {action_emoji}"}
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "✅ Approve", "emoji": True},
                        "style": "primary",
                        "action_id": f"approve_{approval_id}",
                        "value": json.dumps({"action": "approve", "approval_id": approval_id})
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "🔄 Counter-Offer", "emoji": True},
                        "action_id": f"counter_{approval_id}",
                        "value": json.dumps({"action": "counter_offer", "approval_id": approval_id})
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "❌ Reject", "emoji": True},
                        "style": "danger",
                        "action_id": f"reject_{approval_id}",
                        "value": json.dumps({"action": "reject", "approval_id": approval_id})
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "📝 View Details", "emoji": True},
                        "action_id": f"details_{approval_id}",
                        "value": json.dumps({"action": "details", "approval_id": approval_id})
                    }
                ]
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": f"ProcureFlash • Approval ID: {approval_id} • {time.strftime('%Y-%m-%d %H:%M:%S')}"}
                ]
            }
        ]
        return blocks


# Global instance
_slack_tool: SlackTool | None = None


def get_slack_tool() -> SlackTool:
    """Get or create global Slack tool."""
    global _slack_tool
    if _slack_tool is None:
        _slack_tool = SlackTool()
    return _slack_tool