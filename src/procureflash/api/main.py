"""FastAPI application for ProcureFlash."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import structlog

from procureflash.config import get_settings, ensure_directories
from procureflash.moss_client import moss_lifespan, get_moss_client
from procureflash.memory.database import init_db, close_db, get_session
from procureflash.memory.models import (
    NegotiationSession,
    NegotiationRound,
    ActionLog,
    ActionType,
    VerdictStatus,
    AuditExport,
)
from procureflash.inference import (
    InferenceRouter,
    PipelineResult,
    process_document,
)
from procureflash.retrieval.qdrant_client import get_qdrant_client
from procureflash.orchestrator import (
    ActionPlanner,
    ActionExecutor,
    create_action_plan,
    execute_plan,
)
from procureflash.action import (
    get_email_tool,
    get_slack_tool,
    get_browser_tool,
    get_audit_exporter,
    BrowserResult,
)

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan manager."""
    settings = get_settings()

    # Ensure directories
    ensure_directories(settings)
    logger.info("directories_ensured")

    # Initialize database
    await init_db(settings.database)
    logger.info("database_initialized")

    # Initialize Moss client
    async with moss_lifespan() as moss:
        app.state.moss = moss
        logger.info("moss_client_ready")

        # Initialize Qdrant
        qdrant = await get_qdrant_client()
        app.state.qdrant = qdrant
        logger.info("qdrant_client_ready")

        yield

    # Cleanup
    await close_db()
    logger.info("shutdown_complete")


def create_app() -> FastAPI:
    """Create and configure FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="ProcureFlash (VouchFlow)",
        description="Autonomous Procurement & Vendor Compliance Auditor",
        version=settings.version,
        debug=settings.debug,
        lifespan=lifespan,
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Request logging middleware
    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        import time
        start = time.perf_counter()
        response: Response = await call_next(request)
        latency = (time.perf_counter() - start) * 1000
        logger.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=latency,
        )
        return response

    # Health check
    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "service": "procureflash"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        # Check Moss connectivity
        try:
            moss = await get_moss_client()
            await moss.embed_texts(["health check"])
            moss_status = "connected"
        except Exception:
            moss_status = "disconnected"

        # Check Qdrant
        try:
            qdrant = await get_qdrant_client()
            for coll in settings.moss.collections:
                await qdrant.get_collection_info(coll)
            qdrant_status = "connected"
        except Exception:
            qdrant_status = "disconnected"

        return {
            "status": "ready" if moss_status == "connected" and qdrant_status == "connected" else "degraded",
            "moss": moss_status,
            "qdrant": qdrant_status,
            "database": "connected",
        }

    # WebSocket for streaming verdicts
    @app.websocket(settings.ws_path)
    async def websocket_verdicts(websocket: WebSocket):
        await websocket.accept()
        try:
            while True:
                data = await websocket.receive_json()
                # Handle streaming requests
                await websocket.send_json({"status": "received", "data": data})
        except WebSocketDisconnect:
            logger.info("websocket_disconnected")

    # ===========================================
    # Negotiation Session Endpoints
    # ===========================================

    @app.post("/api/v1/sessions")
    async def create_session(vendor_id: str, vendor_name: str, metadata: dict | None = None):
        """Create new negotiation session."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            sess = repos.sessions.create(vendor_id, vendor_name, metadata)
            await repos.commit()
            return {"id": sess.id, "vendor_id": sess.vendor_id, "status": sess.status.value}

    @app.get("/api/v1/sessions/{session_id}")
    async def get_session_endpoint(session_id: int):
        """Get session details."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            sess = repos.sessions.get(session_id)
            if not sess:
                return JSONResponse({"error": "Not found"}, status_code=404)

            rounds = repos.rounds.get_by_session(session_id)
            return {
                "id": sess.id,
                "vendor_id": sess.vendor_id,
                "vendor_name": sess.vendor_name,
                "status": sess.status.value,
                "current_round": sess.current_round,
                "metadata": sess.metadata,
                "created_at": sess.created_at.isoformat(),
                "rounds_count": len(rounds),
            }

    @app.get("/api/v1/sessions/vendor/{vendor_id}/active")
    async def get_active_session(vendor_id: str):
        """Get active session for vendor."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            sess = repos.sessions.get_active_by_vendor(vendor_id)
            if not sess:
                return JSONResponse({"error": "No active session"}, status_code=404)
            return {"id": sess.id, "vendor_id": sess.vendor_id, "status": sess.status.value}

    # ===========================================
    # Round Endpoints - Full Pipeline
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/rounds")
    async def start_round(
        session_id: int,
        document_text: str,
        doc_type: str | None = None,
        auto_execute: bool = True,
    ):
        """
        Start new negotiation round with full inference pipeline.

        Pipeline: Extraction → Retrieval → Verdicts → (Escalation) → Actions
        """
        import time

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            sess = repos.sessions.get(session_id)
            if not sess:
                return JSONResponse({"error": "Session not found"}, status_code=404)

            round_num = repos.sessions.increment_round(session_id)

            # Define retriever functions for the pipeline
            qdrant = await get_qdrant_client()
            moss = await get_moss_client()

            async def policy_retriever(query: str, top_k: int = 5):
                results = await qdrant.hybrid_search(
                    collection="policies",
                    query_text=query,
                    query_vector=await moss.embed_text(query),
                    dense_top_k=top_k,
                )
                return [{"text": r.text, "metadata": r.metadata, "score": r.score} for r in results]

            async def history_retriever(query: str, top_k: int = 5):
                results = await qdrant.hybrid_search(
                    collection="vendor_history",
                    query_text=query,
                    query_vector=await moss.embed_text(query),
                    dense_top_k=top_k,
                )
                return [{"text": r.text, "metadata": r.metadata, "score": r.score} for r in results]

            # Run full inference pipeline
            pipeline_start = time.perf_counter()
            pipeline_result: PipelineResult = await process_document(
                document_text=document_text,
                doc_type_hint=doc_type,
                policy_retriever=policy_retriever,
                history_retriever=history_retriever,
            )
            pipeline_latency = (time.perf_counter() - pipeline_start) * 1000

            # Log extraction action
            extraction_action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.EXTRACTION,
                payload={"document_text": document_text[:500], "doc_type": doc_type},
                result={
                    "doc_type": pipeline_result.extraction.doc_type,
                    "parties": pipeline_result.extraction.parties,
                    "line_items": pipeline_result.extraction.line_items,
                    "clauses": pipeline_result.extraction.clauses,
                    "totals": pipeline_result.extraction.totals,
                    "latency_ms": pipeline_result.extraction.latency_ms,
                },
                latency_ms=int(pipeline_result.extraction.latency_ms),
            )

            # Log retrieval + verdict actions
            for verdict in pipeline_result.verdicts:
                repos.actions.log(
                    session_id=session_id,
                    round_num=round_num,
                    action_type=ActionType.VERDICT,
                    payload={"clause_id": verdict.clause_id, "status": verdict.status},
                    result={
                        "status": verdict.status,
                        "severity": verdict.severity,
                        "confidence": verdict.confidence,
                        "policy_citations": verdict.policy_citations,
                        "history_citations": verdict.history_citations,
                        "violation_details": verdict.violation_details,
                        "suggested_action": verdict.suggested_action,
                        "counter_terms": verdict.counter_terms,
                        "latency_ms": verdict.latency_ms,
                    },
                    latency_ms=int(verdict.latency_ms),
                )

                # Update clause memory
                repos.clause_memory.add_verdict(
                    verdict.clause_id,
                    sess.vendor_id,
                    {
                        "status": verdict.status,
                        "severity": verdict.severity,
                        "policy_citations": verdict.policy_citations,
                        "history_citations": verdict.history_citations,
                    }
                )

            # Create round record
            state_snapshot = {
                "extraction": {
                    "doc_type": pipeline_result.extraction.doc_type,
                    "parties": pipeline_result.extraction.parties,
                    "line_items": pipeline_result.extraction.line_items,
                    "clauses": pipeline_result.extraction.clauses,
                    "totals": pipeline_result.extraction.totals,
                },
                "verdicts": [
                    {
                        "clause_id": v.clause_id,
                        "status": v.status,
                        "severity": v.severity,
                        "confidence": v.confidence,
                        "policy_citations": v.policy_citations,
                        "history_citations": v.history_citations,
                        "violation_details": v.violation_details,
                        "suggested_action": v.suggested_action,
                        "counter_terms": v.counter_terms,
                    }
                    for v in pipeline_result.verdicts
                ],
                "strategy": {
                    "approach": pipeline_result.strategy.approach,
                    "counter_offer": pipeline_result.strategy.counter_offer,
                    "concessions_acceptable": pipeline_result.strategy.concessions_acceptable,
                    "walk_away_conditions": pipeline_result.strategy.walk_away_conditions,
                    "escalation_path": pipeline_result.strategy.escalation_path,
                    "timeline_days": pipeline_result.strategy.timeline_days,
                } if pipeline_result.strategy else None,
                "latencies": {
                    "extraction_ms": pipeline_result.extraction.latency_ms,
                    "verdict_total_ms": sum(v.latency_ms for v in pipeline_result.verdicts),
                    "strategy_ms": pipeline_result.strategy.latency_ms if pipeline_result.strategy else 0,
                    "pipeline_total_ms": pipeline_result.total_latency_ms,
                },
            }
            rnd = repos.rounds.create(session_id, round_num, state_snapshot)
            rnd.our_action_id = extraction_action.id

            # Update round latencies
            verdict_total = sum(v.latency_ms for v in pipeline_result.verdicts)
            strategy_latency = pipeline_result.strategy.latency_ms if pipeline_result.strategy else 0
            repos.rounds.update_latencies(
                session_id,
                round_num,
                total=int(pipeline_result.total_latency_ms),
                extraction=int(pipeline_result.extraction.latency_ms),
                retrieval=0,  # Included in verdict
                verdict=int(verdict_total),
                action=int(strategy_latency),
            )

            # Execute actions if auto_execute and there are violations
            action_results = []
            if auto_execute and (pipeline_result.verdicts or pipeline_result.strategy):
                # Create action plan
                plan = create_action_plan(
                    session_id=session_id,
                    round_num=round_num,
                    verdicts=pipeline_result.verdicts,
                    strategy=pipeline_result.strategy,
                    vendor_email="vendor@example.com",  # Would come from session/vendor data
                    vendor_slack_channel="#procurement-approvals",
                    portal_url=settings.demo.mock_portal_url,
                    po_data={
                        "vendor_name": sess.vendor_name,
                        "line_items": pipeline_result.extraction.line_items,
                        "totals": pipeline_result.extraction.totals,
                        "payment_terms": pipeline_result.extraction.payment_terms,
                    } if pipeline_result.strategy and pipeline_result.strategy.counter_offer.get("terms") else None,
                )

                # Execute plan
                executor = ActionExecutor()
                execution_result = await executor.execute(plan)

                # Log action results
                for step_result in execution_result.step_results:
                    action = repos.actions.log(
                        session_id=session_id,
                        round_num=round_num,
                        action_type=ActionType(step_result.get("action_type", "browser_action").upper()),
                        payload=plan.steps[step_result["step_index"]].params if step_result["step_index"] < len(plan.steps) else {},
                        result=step_result,
                        latency_ms=int(step_result.get("latency_ms", 0)),
                        success=step_result.get("success", False),
                        error=step_result.get("error"),
                    )
                    action_results.append({
                        "action_id": action.id,
                        "type": action.action_type.value,
                        "success": step_result.get("success", False),
                        "latency_ms": step_result.get("latency_ms", 0),
                    })

            await repos.commit()

            return {
                "round_num": round_num,
                "extraction": {
                    "doc_type": pipeline_result.extraction.doc_type,
                    "parties": pipeline_result.extraction.parties,
                    "line_items": pipeline_result.extraction.line_items,
                    "clauses": pipeline_result.extraction.clauses,
                    "totals": pipeline_result.extraction.totals,
                    "latency_ms": pipeline_result.extraction.latency_ms,
                },
                "verdicts": [
                    {
                        "clause_id": v.clause_id,
                        "status": v.status,
                        "severity": v.severity,
                        "confidence": v.confidence,
                        "policy_citations": v.policy_citations,
                        "history_citations": v.history_citations,
                        "violation_details": v.violation_details,
                        "suggested_action": v.suggested_action,
                        "counter_terms": v.counter_terms,
                        "latency_ms": v.latency_ms,
                    }
                    for v in pipeline_result.verdicts
                ],
                "strategy": {
                    "approach": pipeline_result.strategy.approach,
                    "counter_offer": pipeline_result.strategy.counter_offer,
                    "concessions_acceptable": pipeline_result.strategy.concessions_acceptable,
                    "walk_away_conditions": pipeline_result.strategy.walk_away_conditions,
                    "escalation_path": pipeline_result.strategy.escalation_path,
                    "timeline_days": pipeline_result.strategy.timeline_days,
                    "latency_ms": pipeline_result.strategy.latency_ms,
                } if pipeline_result.strategy else None,
                "escalated": pipeline_result.escalated,
                "latencies": {
                    "extraction_ms": pipeline_result.extraction.latency_ms,
                    "verdict_total_ms": verdict_total,
                    "strategy_ms": strategy_latency,
                    "pipeline_total_ms": pipeline_result.total_latency_ms,
                },
                "actions_executed": action_results,
            }

    @app.get("/api/v1/sessions/{session_id}/rounds/{round_num}")
    async def get_round(session_id: int, round_num: int):
        """Get round details."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            rnd = repos.rounds.get(session_id, round_num)
            if not rnd:
                return JSONResponse({"error": "Not found"}, status_code=404)

            actions = repos.actions.get_by_round(session_id, round_num)
            return {
                "round_num": rnd.round_num,
                "state_snapshot": rnd.state_snapshot,
                "latencies": {
                    "total_ms": rnd.total_latency_ms,
                    "extraction_ms": rnd.extraction_latency_ms,
                    "retrieval_ms": rnd.retrieval_latency_ms,
                    "verdict_ms": rnd.verdict_latency_ms,
                    "action_ms": rnd.action_latency_ms,
                },
                "actions": [
                    {
                        "id": a.id,
                        "type": a.action_type.value,
                        "payload": a.payload,
                        "result": a.result,
                        "latency_ms": a.latency_ms,
                        "success": a.success,
                        "timestamp": a.timestamp.isoformat(),
                    }
                    for a in actions
                ],
            }

    # ===========================================
    # Action Endpoints (Direct)
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/actions/email")
    async def send_email(
        session_id: int,
        round_num: int,
        to: str,
        subject: str,
        body: str,
        template: str | None = None,
    ):
        """Send email via EmailTool."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            email_tool = get_email_tool()
            result = await email_tool._send_email(to, subject, body)

            action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.EMAIL_SEND,
                payload={"to": to, "subject": subject, "template": template},
                result={"success": result.success, "message_id": result.message_id, "error": result.error},
                latency_ms=int(result.latency_ms),
                success=result.success,
                error=result.error,
            )
            await repos.commit()

            return {"action_id": action.id, "result": {"success": result.success, "message_id": result.message_id}}

    @app.post("/api/v1/sessions/{session_id}/actions/slack")
    async def post_slack(
        session_id: int,
        round_num: int,
        channel: str,
        title: str = "",
        message: str = "",
        level: str = "info",
    ):
        """Post notification to Slack via SlackTool."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            slack_tool = get_slack_tool()
            result = await slack_tool.post_notification(channel, title, message, level)

            action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.SLACK_POST,
                payload={"channel": channel, "title": title, "message": message, "level": level},
                result={"success": result.success, "ts": result.ts, "error": result.error},
                latency_ms=int(result.latency_ms),
                success=result.success,
                error=result.error,
            )
            await repos.commit()

            return {"action_id": action.id, "result": {"success": result.success, "ts": result.ts}}

    @app.post("/api/v1/sessions/{session_id}/actions/approval_card")
    async def post_approval_card(
        session_id: int,
        round_num: int,
        channel: str,
        vendor_name: str,
        doc_type: str,
        doc_number: str,
        total_value: float,
        verdicts: list[dict[str, Any]],
        recommended_action: str,
        approval_id: str,
    ):
        """Post interactive approval card to Slack."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            slack_tool = get_slack_tool()
            result = await slack_tool.post_approval_card(
                channel=channel,
                vendor_name=vendor_name,
                doc_type=doc_type,
                doc_number=doc_number,
                total_value=total_value,
                round_num=round_num,
                verdicts=verdicts,
                recommended_action=recommended_action,
                approval_id=approval_id,
            )

            action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.SLACK_POST,
                payload={"channel": channel, "approval_id": approval_id, "type": "approval_card"},
                result={"success": result.success, "ts": result.ts, "error": result.error},
                latency_ms=int(result.latency_ms),
                success=result.success,
                error=result.error,
            )
            await repos.commit()

            return {"action_id": action.id, "result": {"success": result.success, "ts": result.ts}}

    @app.post("/api/v1/sessions/{session_id}/actions/browser")
    async def browser_action(
        session_id: int,
        round_num: int,
        action: str,
        params: dict,
    ):
        """Execute browser action via BrowserTool."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            browser_tool = get_browser_tool()

            if action == "submit_po":
                result = await browser_tool.submit_po(
                    portal_url=params.get("portal_url", ""),
                    po_data=params.get("po_data", {}),
                    credentials=params.get("credentials"),
                )
            elif action == "scrape_catalog":
                result = await browser_tool.scrape_catalog(
                    portal_url=params.get("portal_url", ""),
                    category=params.get("category"),
                    credentials=params.get("credentials"),
                )
            elif action == "check_portal":
                result = await browser_tool.check_portal_status(
                    portal_url=params.get("portal_url", ""),
                )
            else:
                result = BrowserResult(
                    success=False,
                    action=action,
                    data={},
                    latency_ms=0,
                    error=f"Unknown action: {action}",
                )

            act = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.BROWSER_ACTION,
                payload={"action": action, "params": params},
                result={"success": result.success, "data": result.data, "error": result.error},
                latency_ms=int(result.latency_ms),
                success=result.success,
                error=result.error,
            )
            await repos.commit()

            return {"action_id": act.id, "result": {"success": result.success, "data": result.data}}

    # ===========================================
    # Checkpoint Endpoints
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/checkpoints")
    async def create_checkpoint(session_id: int, round_num: int):
        """Create checkpoint for crash recovery."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            sess = repos.sessions.get(session_id)
            rnd = repos.rounds.get(session_id, round_num)
            actions = repos.actions.get_by_session(session_id)

            full_state = {
                "session": {
                    "id": sess.id,
                    "vendor_id": sess.vendor_id,
                    "vendor_name": sess.vendor_name,
                    "status": sess.status.value,
                    "current_round": sess.current_round,
                    "metadata": sess.metadata,
                },
                "round": {
                    "round_num": rnd.round_num if rnd else 0,
                    "state_snapshot": rnd.state_snapshot if rnd else {},
                },
                "actions": [
                    {
                        "id": a.id,
                        "round_num": a.round_num,
                        "type": a.action_type.value,
                        "payload": a.payload,
                        "result": a.result,
                    }
                    for a in actions
                ],
            }

            moss = await get_moss_client()
            summary = await moss.summarize(str(full_state))

            cp = repos.checkpoints.create(session_id, round_num, full_state, summary)

            repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.CHECKPOINT,
                payload={"round_num": round_num},
                result={"checkpoint_id": cp.id, "summary": summary},
            )

            await repos.commit()

            return {"checkpoint_id": cp.id, "summary": summary}

    @app.get("/api/v1/sessions/{session_id}/checkpoints/latest")
    async def get_latest_checkpoint(session_id: int):
        """Get latest checkpoint for session."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            cp = repos.checkpoints.get_latest(session_id)
            if not cp:
                return JSONResponse({"error": "No checkpoint found"}, status_code=404)
            return {
                "checkpoint_id": cp.id,
                "round_num": cp.round_num,
                "summary": cp.summary,
                "created_at": cp.created_at.isoformat(),
            }

    @app.post("/api/v1/sessions/{session_id}/resume")
    async def resume_from_checkpoint(session_id: int, checkpoint_id: int | None = None):
        """Resume session from checkpoint."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            if checkpoint_id:
                cp = repos.checkpoints.get_at_round(session_id, checkpoint_id)
            else:
                cp = repos.checkpoints.get_latest(session_id)

            if not cp:
                return JSONResponse({"error": "No checkpoint found"}, status_code=404)

            # Restore session state
            full_state = cp.full_state
            sess = repos.sessions.get(session_id)

            # Update session
            sess.current_round = full_state.get("session", {}).get("current_round", 0)
            sess.metadata = full_state.get("session", {}).get("metadata", {})
            sess.status = full_state.get("session", {}).get("status", "active")

            await repos.commit()

            return {
                "resumed": True,
                "session_id": session_id,
                "round_num": sess.current_round,
                "summary": cp.summary,
            }

    # ===========================================
    # Clause Memory Endpoints
    # ===========================================

    @app.get("/api/v1/memory/clauses/{clause_hash}/vendor/{vendor_id}")
    async def get_clause_memory(clause_hash: str, vendor_id: str):
        """Get historical memory for clause."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            mem = repos.clause_memory.get_history(clause_hash, vendor_id)
            if not mem:
                return JSONResponse({"error": "Not found"}, status_code=404)
            return {
                "clause_hash": mem.clause_hash,
                "vendor_id": mem.vendor_id,
                "policy_id": mem.policy_id,
                "historical_verdicts": mem.historical_verdicts,
                "concession_history": mem.concession_history,
                "occurrence_count": mem.occurrence_count,
                "last_seen": mem.last_seen.isoformat(),
            }

    @app.get("/api/v1/memory/vendor/{vendor_id}/patterns")
    async def get_vendor_patterns(vendor_id: str):
        """Get all clause patterns for vendor."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)
            patterns = repos.clause_memory.get_vendor_patterns(vendor_id)
            return {
                "vendor_id": vendor_id,
                "patterns": [
                    {
                        "clause_hash": p.clause_hash,
                        "policy_id": p.policy_id,
                        "verdict_count": len(p.historical_verdicts),
                        "concession_count": len(p.concession_history),
                        "occurrence_count": p.occurrence_count,
                    }
                    for p in patterns
                ],
            }

    # ===========================================
    # Audit Export
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/export")
    async def export_audit(session_id: int, format: str = "jsonl"):
        """Export audit trail."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            sess = repos.sessions.get(session_id)
            if not sess:
                return JSONResponse({"error": "Session not found"}, status_code=404)

            rounds = repos.rounds.get_by_session(session_id)
            actions = repos.actions.get_by_session(session_id)

            # Get clause memory hits
            clause_hits = []
            for vendor_pattern in repos.clause_memory.get_vendor_patterns(sess.vendor_id):
                clause_hits.append({
                    "clause_id": vendor_pattern.clause_hash,
                    "vendor_id": vendor_pattern.vendor_id,
                    "count": vendor_pattern.occurrence_count,
                    "last_seen": vendor_pattern.last_seen.isoformat(),
                })

            exporter = get_audit_exporter()

            if format == "jsonl":
                result = await exporter.export_jsonl(sess, rounds, actions, clause_hits)
            elif format == "pdf":
                result = await exporter.export_pdf(sess, rounds, actions, clause_hits)
            elif format == "both":
                results = await exporter.export_both(sess, rounds, actions, clause_hits)
                return {"results": [{"file_path": r.file_path, "format": r.format, "size_bytes": r.size_bytes} for r in results]}
            else:
                return JSONResponse({"error": "Invalid format"}, status_code=400)

            # Log export action
            repos.actions.log(
                session_id=session_id,
                round_num=sess.current_round,
                action_type=ActionType.AUDIT_EXPORT,
                payload={"format": format},
                result={"file_path": result.file_path, "size_bytes": result.size_bytes, "success": result.success},
                latency_ms=int(result.latency_ms),
                success=result.success,
                error=result.error,
            )

            await repos.commit()

            return {
                "file_path": result.file_path,
                "size_bytes": result.size_bytes,
                "format": result.format,
                "rounds_included": result.rounds_included,
                "latency_ms": result.latency_ms,
            }

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn
    settings = get_settings()
    uvicorn.run(
        "procureflash.api.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )