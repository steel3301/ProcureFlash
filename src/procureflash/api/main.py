"""FastAPI application for ProcureFlash."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request, Response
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
        start = __import__("time").perf_counter()
        response: Response = await call_next(request)
        latency = (__import__("time").perf_counter() - start) * 1000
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

        return {
            "status": "ready" if moss_status == "connected" else "degraded",
            "moss": moss_status,
            "database": "connected",
        }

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
    async def get_session(session_id: int):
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
    # Round Endpoints
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/rounds")
    async def start_round(session_id: int, document_text: str, doc_type: str | None = None):
        """Start new negotiation round with document processing."""
        import time

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            sess = repos.sessions.get(session_id)
            if not sess:
                return JSONResponse({"error": "Session not found"}, status_code=404)

            round_num = repos.sessions.increment_round(session_id)
            moss = await get_moss_client()

            latencies = {}

            # Tier 1: Extraction
            t0 = time.perf_counter()
            extraction = await moss.extract(document_text, doc_type)
            latencies["extraction_ms"] = int((time.perf_counter() - t0) * 1000)

            # Log extraction action
            extraction_action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.EXTRACTION,
                payload={"document_text": document_text[:500], "doc_type": doc_type},
                result=extraction,
                latency_ms=latencies["extraction_ms"],
            )

            # Tier 2: Retrieval + Verdict for each clause
            clauses = extraction.get("clauses", [])
            verdicts = []
            total_retrieval_ms = 0
            total_verdict_ms = 0

            for clause in clauses:
                clause_text = clause.get("text", "")
                clause_id = clause.get("id", "")

                # Retrieve relevant policies and history
                t1 = time.perf_counter()
                retrieval = await moss.retrieve_multi(clause_text)
                total_retrieval_ms += int((time.perf_counter() - t1) * 1000)

                policy_clauses = [r["text"] for r in retrieval.get("policies", [])]
                history_clauses = [r["text"] for r in retrieval.get("vendor_history", [])]

                # Log retrieval action
                repos.actions.log(
                    session_id=session_id,
                    round_num=round_num,
                    action_type=ActionType.RETRIEVAL,
                    payload={"clause_id": clause_id, "query": clause_text[:200]},
                    result={
                        "policies_found": len(retrieval.get("policies", [])),
                        "history_found": len(retrieval.get("vendor_history", [])),
                    },
                    latency_ms=int((time.perf_counter() - t1) * 1000),
                )

                # Verdict
                t2 = time.perf_counter()
                verdict = await moss.reason(clause_text, policy_clauses, history_clauses)
                total_verdict_ms += int((time.perf_counter() - t2) * 1000)

                verdicts.append({
                    "clause_id": clause_id,
                    "verdict": verdict,
                    "policy_citations": verdict.get("policy_citations", []),
                    "history_citations": verdict.get("history_citations", []),
                })

                # Log verdict action
                repos.actions.log(
                    session_id=session_id,
                    round_num=round_num,
                    action_type=ActionType.VERDICT,
                    payload={"clause_id": clause_id, "clause_text": clause_text[:200]},
                    result=verdict,
                    latency_ms=int((time.perf_counter() - t2) * 1000),
                )

                # Update clause memory
                repos.clause_memory.add_verdict(clause_id, sess.vendor_id, verdict)

            latencies["retrieval_ms"] = total_retrieval_ms
            latencies["verdict_ms"] = total_verdict_ms
            latencies["total_ms"] = sum(latencies.values())

            # Create round record
            state_snapshot = {
                "extraction": extraction,
                "verdicts": verdicts,
                "latencies": latencies,
            }
            rnd = repos.rounds.create(session_id, round_num, state_snapshot)
            rnd.our_action_id = extraction_action.id

            # Update latencies
            repos.rounds.update_latencies(
                session_id,
                round_num,
                total=latencies["total_ms"],
                extraction=latencies["extraction_ms"],
                retrieval=latencies["retrieval_ms"],
                verdict=latencies["verdict_ms"],
            )

            await repos.commit()

            return {
                "round_num": round_num,
                "extraction": extraction,
                "verdicts": verdicts,
                "latencies": latencies,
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
    # Action Endpoints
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
        """Send email (stub - integrates with SMTP)."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            # TODO: Integrate with actual SMTP
            result = {"sent": True, "message_id": f"msg_{int(time.time())}"}

            action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.EMAIL_SEND,
                payload={"to": to, "subject": subject, "template": template},
                result=result,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            await repos.commit()

            return {"action_id": action.id, "result": result}

    @app.post("/api/v1/sessions/{session_id}/actions/slack")
    async def post_slack(
        session_id: int,
        round_num: int,
        channel: str,
        text: str,
        blocks: list[dict] | None = None,
    ):
        """Post to Slack (stub - integrates with Slack Bolt)."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            # TODO: Integrate with actual Slack
            result = {"sent": True, "ts": f"{time.time()}"}

            action = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.SLACK_POST,
                payload={"channel": channel, "text": text, "blocks": blocks},
                result=result,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            await repos.commit()

            return {"action_id": action.id, "result": result}

    @app.post("/api/v1/sessions/{session_id}/actions/browser")
    async def browser_action(
        session_id: int,
        round_num: int,
        action: str,
        params: dict,
    ):
        """Execute browser action (stub - integrates with Playwright)."""
        import time
        t0 = time.perf_counter()

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            # TODO: Integrate with actual Playwright
            result = {"success": True, "action": action}

            act = repos.actions.log(
                session_id=session_id,
                round_num=round_num,
                action_type=ActionType.BROWSER_ACTION,
                payload={"action": action, "params": params},
                result=result,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
            await repos.commit()

            return {"action_id": act.id, "result": result}

    # ===========================================
    # Checkpoint Endpoints
    # ===========================================

    @app.post("/api/v1/sessions/{session_id}/checkpoints")
    async def create_checkpoint(session_id: int, round_num: int):
        """Create checkpoint for crash recovery."""
        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            # Build full state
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

            # Log checkpoint action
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
        import json
        import time
        from pathlib import Path

        async with get_session() as session:
            from procureflash.memory.database import RepositoryFactory
            repos = RepositoryFactory(session)

            sess = repos.sessions.get(session_id)
            if not sess:
                return JSONResponse({"error": "Session not found"}, status_code=404)

            actions = repos.actions.get_by_session(session_id)

            export_dir = Path(get_settings().storage.export_dir)
            export_dir.mkdir(parents=True, exist_ok=True)

            timestamp = int(time.time())
            filename = f"audit_{session_id}_{timestamp}.{format}"
            filepath = export_dir / filename

            if format == "jsonl":
                with open(filepath, "w") as f:
                    for a in actions:
                        f.write(json.dumps({
                            "action_id": a.id,
                            "round_num": a.round_num,
                            "type": a.action_type.value,
                            "payload": a.payload,
                            "result": a.result,
                            "latency_ms": a.latency_ms,
                            "success": a.success,
                            "error": a.error,
                            "timestamp": a.timestamp.isoformat(),
                        }) + "\n")
            elif format == "pdf":
                # TODO: Generate PDF report
                pass

            file_size = filepath.stat().st_size

            export = AuditExport(
                session_id=session_id,
                export_format=format,
                file_path=str(filepath),
                file_size_bytes=file_size,
                rounds_included=sess.current_round,
            )
            session.add(export)

            repos.actions.log(
                session_id=session_id,
                round_num=sess.current_round,
                action_type=ActionType.AUDIT_EXPORT,
                payload={"format": format},
                result={"file_path": str(filepath), "size_bytes": file_size},
            )

            await repos.commit()

            return {"file_path": str(filepath), "size_bytes": file_size, "format": format}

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