# ProcureFlash (VouchFlow)

**Autonomous Procurement & Vendor Compliance Auditor** for the Moss Inference Hackathon — Long-Horizon Agents track.

## Overview

ProcureFlash audits vendor quotes, invoices, and contracts against company policies and historical vendor data in **sub-200ms** using Moss Inference colocated retrieval + inference. It maintains persistent memory across multi-day negotiations and triggers autonomous remediation actions.

## Architecture (4 Layers)

| Layer | Component | Technology | Target |
|-------|-----------|------------|--------|
| 1 | Document Ingestion & Colocated Indexing | Qdrant + Moss Embeddings | <10ms retrieval |
| 2 | Multi-Tier Inference | Moss SLM (extraction) + fastlane-1 (reasoning) | <200ms TTFT |
| 3 | Persistent Memory | SQLite WAL + Redis cache | Multi-day continuity |
| 4 | Action Layer | Playwright, SMTP, Slack, WeasyPrint | Autonomous remediation |

## Latency Budget

| Stage | Target |
|-------|--------|
| Clause Extraction (SLM) | ~45 ms |
| Policy + History Lookup | <10 ms |
| Compliance Verdict TTFT | ~90 ms |
| Tool Dispatch / State Write | ~25 ms |
| **Total E2E Decision** | **~170 ms** |

## Quick Start

```bash
# Install dependencies
pip install -e ".[dev]"

# Initialize database
procureflash init-db

# Run migrations
procureflash migrate

# Run ETL (loads demo data)
procureflash etl

# Start server
procureflash serve

# Run benchmarks
procureflash benchmark

# Health check
procureflash health
```

## Configuration

Copy `.env.example` to `.env` and configure:

```bash
cp .env.example .env
```

Key settings in `config/`:
- `moss.toml` — Moss Inference models, retrieval, inference params
- `settings.toml` — App, database, Redis, Qdrant, action layer config

## Data Sources

| Source | Description | Collection |
|--------|-------------|------------|
| Kaggle Procurement KPI | ~700 PO records | vendor_history |
| CUAD Contracts | 500+ contracts, 41 categories | contracts |
| ERPNext/IDURAR Demo | Vendors, RFQs, POs, price lists | policies, vendor_history |
| OpenProcurement/OCDS | Tenders, awards, contracts | policies, contracts |

## API Endpoints

```
POST   /api/v1/sessions                    # Create negotiation session
GET    /api/v1/sessions/{id}               # Get session
POST   /api/v1/sessions/{id}/rounds        # Process document (extraction + verdicts)
GET    /api/v1/sessions/{id}/rounds/{num}  # Get round details
POST   /api/v1/sessions/{id}/actions/email # Send email
POST   /api/v1/sessions/{id}/actions/slack # Post Slack approval card
POST   /api/v1/sessions/{id}/actions/browser # Browser action
POST   /api/v1/sessions/{id}/checkpoints   # Create checkpoint
GET    /api/v1/sessions/{id}/checkpoints/latest # Get latest checkpoint
GET    /api/v1/memory/clauses/{hash}/vendor/{id} # Get clause memory
POST   /api/v1/sessions/{id}/export        # Export audit trail
```

## Demo Scenario (Grand Finale)

1. Upload vendor quote PDF with 3 hidden policy violations
2. VouchFlow audits all clauses in <200ms per check
3. Catches historical price discrepancy via persistent memory
4. Triggers Action Layer: counter-offer → manager approval → browser auto-fills PO

## Project Structure

```
procureflash/
├── config/              # Configuration files
│   ├── moss.toml        # Moss Inference config
│   ├── settings.toml    # App settings
│   └── prompts/         # Prompt templates
├── src/procureflash/
│   ├── api/             # FastAPI endpoints
│   ├── cli/             # Typer CLI
│   ├── ingestion/       # ETL pipelines
│   ├── inference/       # Tier 1/2/3 inference
│   ├── memory/          # SQLite models, repositories
│   ├── retrieval/       # Qdrant client
│   ├── action/          # Browser, Email, Slack, Audit
│   └── orchestrator/    # Planner, Executor, Validator
├── tests/
│   ├── benchmarks/      # Latency benchmarks
│   ├── unit/            # Unit tests
│   └── integration/     # Integration tests
├── desktop/             # Tauri + React demo app
├── alembic.ini          # Migration config
└── pyproject.toml       # Dependencies
```

## Hackathon Timeline

- **Phase 0** (Now–Dec 23): Foundation, memory schema, Moss env ✓
- **Phase 1** (Dec 24–Jan 7): Core pipeline (extraction, reasoning, actions)
- **Phase 2** (Jan 8–Jan 20): Build sprint (browser, voice, proactive engine)
- **Phase 3** (Jan 21–Jan 23): Grand Finale prep
- **City Finale**: Bengaluru (Jan 24, 2027, AI House)

## License

MIT