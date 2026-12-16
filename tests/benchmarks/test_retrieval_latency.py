"""Benchmark for retrieval latency testing."""
from __future__ import annotations

import asyncio
import random
import statistics
import time
from dataclasses import dataclass
from typing import Any

import pytest
import structlog

from procureflash.config import get_settings
from procureflash.moss_client import get_moss_client
from procureflash.retrieval.qdrant_client import get_qdrant_client

logger = structlog.get_logger(__name__)


@dataclass
class LatencyStats:
    """Latency statistics."""
    count: int
    mean_ms: float
    median_ms: float
    p50_ms: float
    p90_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float


def calculate_stats(latencies: list[float]) -> LatencyStats:
    """Calculate latency statistics."""
    if not latencies:
        return LatencyStats(0, 0, 0, 0, 0, 0, 0, 0, 0)

    sorted_lat = sorted(latencies)
    n = len(sorted_lat)

    def percentile(p: float) -> float:
        idx = int(n * p / 100)
        return sorted_lat[min(idx, n - 1)]

    return LatencyStats(
        count=n,
        mean_ms=statistics.mean(latencies),
        median_ms=statistics.median(latencies),
        p50_ms=percentile(50),
        p90_ms=percentile(90),
        p95_ms=percentile(95),
        p99_ms=percentile(99),
        min_ms=min(latencies),
        max_ms=max(latencies),
    )


class RetrievalBenchmark:
    """Benchmark suite for retrieval latency."""

    def __init__(self):
        self.settings = get_settings()
        self.moss = None
        self.qdrant = None

    async def setup(self):
        """Initialize clients."""
        self.moss = await get_moss_client()
        self.qdrant = await get_qdrant_client()

    async def benchmark_embedding(self, texts: list[str], iterations: int = 10) -> LatencyStats:
        """Benchmark text embedding."""
        latencies = []

        for _ in range(iterations):
            start = time.perf_counter()
            await self.moss.embed_texts(texts)
            latencies.append((time.perf_counter() - start) * 1000)

        return calculate_stats(latencies)

    async def benchmark_dense_search(
        self,
        collection: str,
        query_vectors: list[list[float]],
        top_k: int = 5,
        iterations: int = 50,
    ) -> LatencyStats:
        """Benchmark dense vector search."""
        latencies = []

        for _ in range(iterations):
            query = random.choice(query_vectors)
            start = time.perf_counter()
            await self.qdrant.dense_search(collection, query, top_k=top_k)
            latencies.append((time.perf_counter() - start) * 1000)

        return calculate_stats(latencies)

    async def benchmark_hybrid_search(
        self,
        collection: str,
        queries: list[tuple[str, list[float]]],  # (text, vector)
        sparse_top_k: int = 50,
        dense_top_k: int = 5,
        iterations: int = 50,
    ) -> LatencyStats:
        """Benchmark hybrid search."""
        latencies = []

        for _ in range(iterations):
            query_text, query_vector = random.choice(queries)
            start = time.perf_counter()
            await self.qdrant.hybrid_search(
                collection=collection,
                query_text=query_text,
                query_vector=query_vector,
                sparse_top_k=sparse_top_k,
                dense_top_k=dense_top_k,
            )
            latencies.append((time.perf_counter() - start) * 1000)

        return calculate_stats(latencies)

    async def benchmark_full_pipeline(
        self,
        test_clauses: list[str],
        iterations: int = 20,
    ) -> dict[str, LatencyStats]:
        """Benchmark full retrieval pipeline: embed -> hybrid search."""
        results = {}

        # Pre-embed test clauses
        query_vectors = await self.moss.embed_texts(test_clauses)
        queries = list(zip(test_clauses, query_vectors))

        # Benchmark each collection
        for collection in self.settings.moss.collections:
            stats = await self.benchmark_hybrid_search(
                collection=collection,
                queries=queries,
                iterations=iterations,
            )
            results[collection] = stats

        return results


# ===========================================
# Pytest Benchmarks
# ===========================================

@pytest.fixture(scope="session")
async def benchmark():
    """Create benchmark instance."""
    bench = RetrievalBenchmark()
    await bench.setup()
    return bench


@pytest.mark.benchmark
@pytest.mark.asyncio
async def test_embedding_latency(benchmark: RetrievalBenchmark):
    """Test embedding latency with batch sizes."""
    # Generate test texts
    test_texts = [f"Test clause {i} with procurement terms and conditions" for i in range(32)]

    # Test different batch sizes
    for batch_size in [1, 8, 16, 32]:
        texts = test_texts[:batch_size]
        stats = await benchmark.benchmark_embedding(texts, iterations=20)

        logger.info(
            "embedding_benchmark",
            batch_size=batch_size,
            mean_ms=stats.mean_ms,
            p99_ms=stats.p99_ms,
        )

        # Assert p99 < 50ms for batch of 32
        if batch_size == 32:
            assert stats.p99_ms < 50, f"Embedding p99 {stats.p99_ms}ms exceeds 50ms target"


@pytest.mark.benchmark
@pytest.mark.asyncio
async def test_dense_search_latency(benchmark: RetrievalBenchmark):
    """Test dense search latency."""
    # Generate random query vectors (1024 dim)
    query_vectors = [
        [random.random() for _ in range(1024)]
        for _ in range(100)
    ]

    for collection in ["policies", "vendor_history", "contracts"]:
        stats = await benchmark.benchmark_dense_search(
            collection=collection,
            query_vectors=query_vectors,
            top_k=5,
            iterations=100,
        )

        logger.info(
            "dense_search_benchmark",
            collection=collection,
            mean_ms=stats.mean_ms,
            p99_ms=stats.p99_ms,
        )

        # Assert p99 < 10ms for dense search
        assert stats.p99_ms < 10, f"Dense search p99 {stats.p99_ms}ms exceeds 10ms target"


@pytest.mark.benchmark
@pytest.mark.asyncio
async def test_hybrid_search_latency(benchmark: RetrievalBenchmark):
    """Test hybrid search latency."""
    # Generate test queries
    test_clauses = [
        "Payment terms net 30 days required",
        "Price variance not to exceed 5 percent",
        "ISO 9001 certification mandatory",
        "Delivery within 14 business days",
        "Indemnification for intellectual property",
        "Limitation of liability cap at contract value",
        "Termination for convenience with 30 days notice",
        "Confidentiality obligations survive termination",
        "Force majeure clause standard",
        "Governing law jurisdiction Delaware",
    ]
    query_vectors = await benchmark.moss.embed_texts(test_clauses)
    queries = list(zip(test_clauses, query_vectors))

    for collection in ["policies", "vendor_history", "contracts"]:
        stats = await benchmark.benchmark_hybrid_search(
            collection=collection,
            queries=queries,
            sparse_top_k=50,
            dense_top_k=5,
            iterations=50,
        )

        logger.info(
            "hybrid_search_benchmark",
            collection=collection,
            mean_ms=stats.mean_ms,
            p99_ms=stats.p99_ms,
        )

        # Assert p99 < 10ms for hybrid search
        assert stats.p99_ms < 10, f"Hybrid search p99 {stats.p99_ms}ms exceeds 10ms target"


@pytest.mark.benchmark
@pytest.mark.asyncio
async def test_full_pipeline_latency(benchmark: RetrievalBenchmark):
    """Test full retrieval pipeline latency."""
    test_clauses = [
        "Payment terms net 30 days required for all purchase orders",
        "Maximum price variance of 5 percent from contracted rates",
        "Vendor must maintain ISO 9001 certification",
        "Delivery SLA 99 percent on-time within 14 days",
        "Indemnification for IP infringement claims",
        "Liability capped at total contract value",
        "Termination for convenience with 30 days written notice",
        "Confidentiality obligations survive for 3 years",
        "Force majeure events excuse performance",
        "Governing law State of Delaware",
    ]

    results = await benchmark.benchmark_full_pipeline(test_clauses, iterations=30)

    total_latencies = []
    for collection, stats in results.items():
        logger.info(
            "full_pipeline_benchmark",
            collection=collection,
            mean_ms=stats.mean_ms,
            p99_ms=stats.p99_ms,
        )
        total_latencies.extend([stats.p99_ms])

    # Overall pipeline should be < 10ms p99 per collection
    avg_p99 = statistics.mean(total_latencies)
    assert avg_p99 < 10, f"Average pipeline p99 {avg_p99}ms exceeds 10ms target"


# ===========================================
# Standalone Runner
# ===========================================

async def run_benchmarks():
    """Run all benchmarks and print results."""
    print("=" * 60)
    print("ProcureFlash Retrieval Latency Benchmarks")
    print("=" * 60)

    benchmark = RetrievalBenchmark()
    await benchmark.setup()

    # Warmup
    print("\nWarming up...")
    await benchmark.moss.embed_texts(["warmup"] * 10)
    for coll in ["policies", "vendor_history", "contracts"]:
        await benchmark.qdrant.dense_search(coll, [0.0] * 1024, top_k=5)

    # Test data
    test_clauses = [
        "Payment terms net 30 days required for all purchase orders",
        "Maximum price variance of 5 percent from contracted rates",
        "Vendor must maintain ISO 9001 certification",
        "Delivery SLA 99 percent on-time within 14 days",
        "Indemnification for IP infringement claims",
        "Liability capped at total contract value",
        "Termination for convenience with 30 days written notice",
        "Confidentiality obligations survive for 3 years",
        "Force majeure events excuse performance",
        "Governing law State of Delaware",
    ]

    print("\n1. Embedding Latency")
    print("-" * 40)
    for batch_size in [1, 8, 16, 32]:
        texts = test_clauses[:batch_size] * (batch_size // len(test_clauses) + 1)
        texts = texts[:batch_size]
        stats = await benchmark.benchmark_embedding(texts, iterations=20)
        print(f"  Batch {batch_size:2d}: mean={stats.mean_ms:6.2f}ms  p99={stats.p99_ms:6.2f}ms  max={stats.max_ms:6.2f}ms")

    print("\n2. Dense Search Latency")
    print("-" * 40)
    query_vectors = [[random.random() for _ in range(1024)] for _ in range(100)]
    for collection in ["policies", "vendor_history", "contracts"]:
        stats = await benchmark.benchmark_dense_search(
            collection=collection,
            query_vectors=query_vectors,
            top_k=5,
            iterations=100,
        )
        print(f"  {collection:15s}: mean={stats.mean_ms:6.2f}ms  p99={stats.p99_ms:6.2f}ms  max={stats.max_ms:6.2f}ms")

    print("\n3. Hybrid Search Latency")
    print("-" * 40)
    query_vectors = await benchmark.moss.embed_texts(test_clauses)
    queries = list(zip(test_clauses, query_vectors))
    for collection in ["policies", "vendor_history", "contracts"]:
        stats = await benchmark.benchmark_hybrid_search(
            collection=collection,
            queries=queries,
            sparse_top_k=50,
            dense_top_k=5,
            iterations=50,
        )
        print(f"  {collection:15s}: mean={stats.mean_ms:6.2f}ms  p99={stats.p99_ms:6.2f}ms  max={stats.max_ms:6.2f}ms")

    print("\n4. Full Pipeline Latency")
    print("-" * 40)
    results = await benchmark.benchmark_full_pipeline(test_clauses, iterations=30)
    total_p99 = []
    for collection, stats in results.items():
        print(f"  {collection:15s}: mean={stats.mean_ms:6.2f}ms  p99={stats.p99_ms:6.2f}ms")
        total_p99.append(stats.p99_ms)

    avg_p99 = statistics.mean(total_p99)
    print(f"\n  Average p99 across collections: {avg_p99:.2f}ms")
    print(f"  Target: < 10ms")
    print(f"  Status: {'PASS' if avg_p99 < 10 else 'FAIL'}")

    print("\n" + "=" * 60)
    print("Benchmark Complete")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(run_benchmarks())