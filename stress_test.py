#!/usr/bin/env python3
"""
Stress test for ProcureFlash - 100 concurrent negotiations
Moss Inference Hackathon — Long-Horizon Agents Track
"""

import asyncio
import random
import statistics
import time
from dataclasses import dataclass
from typing import List

from procureflash.config import get_settings
from procureflash.memory.database import init_db, get_session
from procureflash.inference.router import InferenceRouter
from procureflash.retrieval.qdrant_client import get_qdrant_client
from procureflash.moss_client import get_moss_client
from procureflash.memory.models import NegotiationSession


@dataclass
class StressResult:
    """Result of a single stress test run."""
    session_id: int
    round_num: int
    success: bool
    extraction_latency_ms: float
    retrieval_latency_ms: float
    verdict_latency_ms: float
    total_latency_ms: float
    error: str = ""


@dataclass
class StressStats:
    """Aggregated stress test statistics."""
    total_runs: int
    successful: int
    failed: int
    success_rate: float
    avg_extraction_ms: float
    avg_retrieval_ms: float
    avg_verdict_ms: float
    avg_total_ms: float
    p50_total_ms: float
    p90_total_ms: float
    p95_total_ms: float
    p99_total_ms: float
    max_total_ms: float
    errors: List[str]


def calculate_percentile(values: List[float], percentile: float) -> float:
    """Calculate percentile."""
    if not values:
        return 0.0
    sorted_vals = sorted(values)
    idx = int(len(sorted_vals) * percentile / 100)
    return sorted_vals[min(idx, len(sorted_vals) - 1)]


async def run_single_negotiation(
    session_id: int,
    round_num: int,
    router: InferenceRouter,
    policy_retriever,
    history_retriever,
) -> StressResult:
    """Run a single negotiation round."""
    
    # Generate varied quote text
    quote_variations = [
        """Vendor Quote #Q-2027-{:03d}
Acme Industrial Supplies
Payment Terms: Net 45 days
Price Variance: 8% increase from last quarter
ISO 9001 Certification: Not provided
Delivery: 14 business days
Total: $9,450""",
        """Vendor Quote #Q-2027-{:03d}
Beta Supplies
Payment Terms: Net 30 days
Price Variance: 3% discount for volume
ISO 9001 Certification: Provided
Delivery: 10 business days
Total: $12,300""",
        """Vendor Quote #Q-2027-{:03d}
Gamma Corp
Payment Terms: Net 60 days
Price Variance: 12% increase
ISO 9001 Certification: Not provided
Delivery: 21 business days
Total: $7,800""",
    ]
    
    quote_text = random.choice(quote_variations).format(random.randint(1, 999))
    
    try:
        result = await router.process_document(
            document_text=quote_text,
            doc_type_hint="quote",
            policy_retriever=policy_retriever,
            history_retriever=history_retriever,
        )
        
        extraction_latency = result.extraction.latency_ms
        verdict_latency = sum(v.latency_ms for v in result.verdicts)
        retrieval_latency = result.stage_latencies.get("verdict_ms", 0) - verdict_latency
        total_latency = result.total_latency_ms
        
        return StressResult(
            session_id=session_id,
            round_num=round_num,
            success=True,
            extraction_latency_ms=extraction_latency,
            retrieval_latency_ms=max(0, retrieval_latency),
            verdict_latency_ms=verdict_latency,
            total_latency_ms=total_latency,
        )
    except Exception as e:
        return StressResult(
            session_id=session_id,
            round_num=round_num,
            success=False,
            extraction_latency_ms=0,
            retrieval_latency_ms=0,
            verdict_latency_ms=0,
            total_latency_ms=0,
            error=str(e),
        )


async def run_stress_test(
    concurrent_negotiations: int = 100,
    rounds_per_session: int = 3,
) -> StressStats:
    """Run stress test with concurrent negotiations."""
    
    print(f"\n{'='*70}")
    print(f"  STRESS TEST: {concurrent_negotiations} Concurrent Negotiations")
    print(f"  Rounds per session: {rounds_per_session}")
    print(f"{'='*70}\n")
    
    # Initialize
    settings = get_settings()
    await init_db(settings.database)
    
    moss = await get_moss_client()
    qdrant = await get_qdrant_client()
    router = InferenceRouter()
    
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
    
    # Create sessions
    print("Creating sessions...")
    sessions = []
    async with get_session() as session:
        from procureflash.memory.database import RepositoryFactory
        repos = RepositoryFactory(session)
        for i in range(concurrent_negotiations):
            sess = await repos.sessions.create(f'VEND-{i:03d}', f'Vendor {i}')
            await repos.commit()
            sessions.append(sess.id)
    
    print(f"Created {len(sessions)} sessions")
    
    # Run concurrent negotiations
    print(f"\nRunning {concurrent_negotiations} concurrent negotiations...")
    print("=" * 70)
    
    all_results = []
    start_time = time.perf_counter()
    
    # Process in batches to avoid overwhelming the system
    batch_size = 20
    for batch_start in range(0, concurrent_negotiations, batch_size):
        batch_end = min(batch_start + batch_size, concurrent_negotiations)
        batch_sessions = sessions[batch_start:batch_end]
        
        print(f"  Batch {batch_start//batch_size + 1}: sessions {batch_start+1}-{batch_end}")
        
        # Run all rounds for this batch concurrently
        tasks = []
        for session_id in batch_sessions:
            for round_num in range(1, rounds_per_session + 1):
                tasks.append(run_single_negotiation(
                    session_id, round_num, router, policy_retriever, history_retriever
                ))
        
        batch_results = await asyncio.gather(*tasks, return_exceptions=True)
        
        for result in batch_results:
            if isinstance(result, Exception):
                all_results.append(StressResult(
                    session_id=0, round_num=0, success=False,
                    extraction_latency_ms=0, retrieval_latency_ms=0,
                    verdict_latency_ms=0, total_latency_ms=0,
                    error=str(result)
                ))
            else:
                all_results.append(result)
        
        # Small delay between batches
        await asyncio.sleep(0.1)
    
    total_time = time.perf_counter() - start_time
    
    # Calculate statistics
    successful = [r for r in all_results if r.success]
    failed = [r for r in all_results if not r.success]
    
    if successful:
        extraction_latencies = [r.extraction_latency_ms for r in successful]
        retrieval_latencies = [r.retrieval_latency_ms for r in successful]
        verdict_latencies = [r.verdict_latency_ms for r in successful]
        total_latencies = [r.total_latency_ms for r in successful]
    else:
        extraction_latencies = retrieval_latencies = verdict_latencies = total_latencies = [0]
    
    errors = [r.error for r in failed if r.error]
    
    stats = StressStats(
        total_runs=len(all_results),
        successful=len(successful),
        failed=len(failed),
        success_rate=len(successful) / len(all_results) * 100 if all_results else 0,
        avg_extraction_ms=statistics.mean(extraction_latencies),
        avg_retrieval_ms=statistics.mean(retrieval_latencies),
        avg_verdict_ms=statistics.mean(verdict_latencies),
        avg_total_ms=statistics.mean(total_latencies),
        p50_total_ms=calculate_percentile(total_latencies, 50),
        p90_total_ms=calculate_percentile(total_latencies, 90),
        p95_total_ms=calculate_percentile(total_latencies, 95),
        p99_total_ms=calculate_percentile(total_latencies, 99),
        max_total_ms=max(total_latencies) if total_latencies else 0,
        errors=errors[:10],  # Top 10 errors
    )
    
    # Print results
    print(f"\n{'='*70}")
    print(f"  STRESS TEST RESULTS")
    print(f"{'='*70}")
    print(f"  Total Runs:          {stats.total_runs}")
    print(f"  Successful:          {stats.successful}")
    print(f"  Failed:              {stats.failed}")
    print(f"  Success Rate:        {stats.success_rate:.1f}%")
    print(f"  Total Time:          {total_time:.1f}s")
    print(f"  Throughput:          {stats.total_runs/total_time:.1f} runs/sec")
    print(f"\n  Latency Breakdown (ms):")
    print(f"    Extraction (avg):  {stats.avg_extraction_ms:.1f}")
    print(f"    Retrieval (avg):   {stats.avg_retrieval_ms:.1f}")
    print(f"    Verdict (avg):     {stats.avg_verdict_ms:.1f}")
    print(f"    Total (avg):       {stats.avg_total_ms:.1f}")
    print(f"\n  Total Latency Percentiles:")
    print(f"    P50:               {stats.p50_total_ms:.1f}ms")
    print(f"    P90:               {stats.p90_total_ms:.1f}ms")
    print(f"    P95:               {stats.p95_total_ms:.1f}ms")
    print(f"    P99:               {stats.p99_total_ms:.1f}ms")
    print(f"    Max:               {stats.max_total_ms:.1f}ms")
    
    if errors:
        print(f"\n  Errors (top 10):")
        for err in errors:
            print(f"    - {err[:100]}")
    
    # Pass/fail criteria
    print(f"\n{'='*70}")
    print(f"  PASS/FAIL CRITERIA:")
    p99_pass = stats.p99_total_ms < 5000  # 5 seconds for full pipeline under load
    success_rate_pass = stats.success_rate >= 95
    print(f"    P99 < 5000ms:      {'PASS' if p99_pass else 'FAIL'} ({stats.p99_total_ms:.1f}ms)")
    print(f"    Success Rate >=95%: {'PASS' if success_rate_pass else 'FAIL'} ({stats.success_rate:.1f}%)")
    print(f"    Overall:           {'PASS' if p99_pass and success_rate_pass else 'FAIL'}")
    print(f"{'='*70}\n")
    
    return stats


if __name__ == "__main__":
    asyncio.run(run_stress_test(concurrent_negotiations=100, rounds_per_session=3))