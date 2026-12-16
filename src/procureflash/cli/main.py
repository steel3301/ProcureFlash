"""CLI entry point for ProcureFlash."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from procureflash.config import get_settings, ensure_directories
from procureflash.ingestion.etl import run_all_etl
from procureflash.memory.database import init_db, close_db

app = typer.Typer(
    name="procureflash",
    help="ProcureFlash (VouchFlow) - Autonomous Procurement & Vendor Compliance Auditor",
    add_completion=False,
)
console = Console()


@app.callback()
def callback():
    """ProcureFlash CLI."""
    settings = get_settings()
    ensure_directories(settings)


@app.command()
def init_db_cmd():
    """Initialize database tables."""
    async def _init():
        settings = get_settings()
        await init_db(settings.database)
        console.print("[green]Database initialized[/green]")

    asyncio.run(_init())


@app.command()
def migrate(revision: str = "head"):
    """Run database migrations."""
    import subprocess
    result = subprocess.run(["alembic", "upgrade", revision], capture_output=True, text=True)
    if result.returncode == 0:
        console.print(f"[green]Migration to {revision} complete[/green]")
    else:
        console.print(f"[red]Migration failed: {result.stderr}[/red]")
        raise typer.Exit(1)


@app.command()
def create_migration(message: str):
    """Create new migration."""
    import subprocess
    result = subprocess.run(
        ["alembic", "revision", "--autogenerate", "-m", message],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        console.print(f"[green]Migration created: {message}[/green]")
    else:
        console.print(f"[red]Failed: {result.stderr}[/red]")
        raise typer.Exit(1)


@app.command()
def etl(
    kaggle_csv: Optional[Path] = typer.Option(None, "--kaggle", help="Kaggle CSV path"),
    cuad_dir: Optional[Path] = typer.Option(None, "--cuad", help="CUAD directory"),
    erpnext_url: Optional[str] = typer.Option(None, "--erpnext-url", help="ERPNext API URL"),
    openprocurement_dir: Optional[Path] = typer.Option(None, "--openprocurement", help="OpenProcurement directory"),
):
    """Run ETL pipelines for all data sources."""
    async def _run():
        results = await run_all_etl(
            kaggle_csv=str(kaggle_csv) if kaggle_csv else "",
            cuad_dir=str(cuad_dir) if cuad_dir else "",
            erpnext_url=erpnext_url or "",
            openprocurement_dir=str(openprocurement_dir) if openprocurement_dir else "",
        )

        table = Table(title="ETL Results")
        table.add_column("Source", style="cyan")
        table.add_column("Records", style="green", justify="right")

        for source, count in results.items():
            table.add_row(source, str(count))

        console.print(table)

    asyncio.run(_run())


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0", "--host", help="Host to bind"),
    port: int = typer.Option(8000, "--port", help="Port to bind"),
    reload: bool = typer.Option(False, "--reload", help="Enable auto-reload"),
):
    """Start FastAPI server."""
    import uvicorn
    settings = get_settings()
    uvicorn.run(
        "procureflash.api.main:app",
        host=host,
        port=port,
        reload=reload,
    )


@app.command()
def benchmark():
    """Run retrieval latency benchmarks."""
    from procureflash.benchmarks.test_retrieval_latency import run_benchmarks
    asyncio.run(run_benchmarks())


@app.command()
def demo(
    vendor: str = typer.Option("Acme Industrial Supplies", "--vendor", help="Demo vendor"),
    quote_file: Optional[Path] = typer.Option(None, "--quote", help="Quote PDF to audit"),
):
    """Run demo scenario."""
    console.print(f"[bold]Running demo for vendor: {vendor}[/bold]")
    # TODO: Implement demo scenario
    console.print("[yellow]Demo not yet implemented[/yellow]")


@app.command()
def health():
    """Check system health."""
    async def _check():
        from procureflash.moss_client import get_moss_client
        from procureflash.memory.database import get_session

        settings = get_settings()
        console.print(f"[bold]ProcureFlash Health Check[/bold]")
        console.print(f"Version: {settings.version}")
        console.print(f"Environment: {settings.environment}")

        # Check Moss
        try:
            moss = await get_moss_client()
            await moss.embed_texts(["health check"])
            console.print("[green][OK] Moss Inference: Connected[/green]")
        except Exception as e:
            console.print(f"[red][FAIL] Moss Inference: {e}[/red]")

        # Check Database
        try:
            from sqlalchemy import text
            async with get_session() as session:
                await session.execute(text("SELECT 1"))
            console.print("[green][OK] Database: Connected[/green]")
        except Exception as e:
            console.print(f"[red][FAIL] Database: {e}[/red]")

        # Check Qdrant
        try:
            from procureflash.retrieval.qdrant_client import get_qdrant_client
            qdrant = await get_qdrant_client()
            for coll in settings.moss.collections:
                info = await qdrant.get_collection_info(coll)
                console.print(f"[green][OK] Qdrant ({coll}): {info['points_count']} points[/green]")
        except Exception as e:
            console.print(f"[red][FAIL] Qdrant: {e}[/red]")

    asyncio.run(_check())


if __name__ == "__main__":
    app()