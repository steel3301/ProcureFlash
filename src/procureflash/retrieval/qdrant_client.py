"""Qdrant retrieval client for clause-level search."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from qdrant_client import AsyncQdrantClient
from qdrant_client.models import (
    Distance,
    Filter,
    FieldCondition,
    MatchValue,
    PointStruct,
    SearchParams,
    VectorParams,
)
import structlog

from procureflash.config import get_settings, QdrantConfig, MossConfig

logger = structlog.get_logger(__name__)


@dataclass
class RetrievalResult:
    """Result from hybrid retrieval."""
    id: str
    text: str
    metadata: dict[str, Any]
    score: float
    sparse_score: float | None = None
    dense_score: float | None = None


class QdrantRetrieval:
    """
    Qdrant client for clause-level retrieval with hybrid search.
    Manages collections: policies, vendor_history, contracts.
    """

    def __init__(
        self,
        qdrant_config: QdrantConfig | None = None,
        moss_config: MossConfig | None = None,
    ):
        self.qdrant_config = qdrant_config or get_settings().qdrant
        self.moss_config = moss_config or get_settings().moss
        self._client: Optional[AsyncQdrantClient] = None
        self._collections_initialized = False

    async def initialize(self) -> None:
        """Initialize Qdrant client and collections."""
        if self._client is not None:
            return

        if self.qdrant_config.embedded:
            # Embedded mode - Qdrant runs in-process
            self._client = AsyncQdrantClient(
                path=self.qdrant_config.path,
            )
        else:
            # Standalone mode
            self._client = AsyncQdrantClient(
                host="localhost",
                port=self.qdrant_config.http_port,
                grpc_port=self.qdrant_config.grpc_port,
            )

        await self._ensure_collections()
        self._collections_initialized = True
        logger.info("qdrant_initialized", collections=self.moss_config.collections)

    async def _ensure_collections(self) -> None:
        """Create collections if they don't exist."""
        for collection_name in self.moss_config.collections:
            exists = await self._client.collection_exists(collection_name)
            if not exists:
                await self._client.create_collection(
                    collection_name=collection_name,
                    vectors_config=VectorParams(
                        size=1024,  # Moss embedding dimension
                        distance=Distance.COSINE,
                    ),
                    # Enable payload indexing for filtering
                    on_disk_payload=True,
                )
                logger.info("collection_created", collection=collection_name)

    async def close(self) -> None:
        """Close Qdrant client."""
        if self._client:
            await self._client.close()
            self._client = None

    # ===========================================
    # Indexing
    # ===========================================

    def _generate_uuid(self, original_id: str) -> str:
        """Generate deterministic UUID from original ID."""
        # Use namespace UUID for deterministic generation
        namespace = uuid.UUID('6ba7b810-9dad-11d1-80b4-00c04fd430c8')  # DNS namespace
        return str(uuid.uuid5(namespace, original_id))

    async def upsert_clauses(
        self,
        collection: str,
        clauses: list[dict[str, Any]],
        embeddings: list[list[float]],
    ) -> int:
        """
        Upsert clauses with embeddings.

        clauses: [{id, text, metadata: {category, source_doc, version, vendor_id?, policy_id?}}]
        embeddings: list of vectors matching clauses
        """
        if not self._collections_initialized:
            await self.initialize()

        points = []
        for clause, embedding in zip(clauses, embeddings):
            point_id = self._generate_uuid(clause["id"])
            point = PointStruct(
                id=point_id,
                vector=embedding,
                payload={
                    "text": clause["text"],
                    "metadata": clause.get("metadata", {}),
                    "original_id": clause["id"],  # Store original ID for reference
                },
            )
            points.append(point)

        # Batch upsert
        batch_size = 100
        total = 0
        for i in range(0, len(points), batch_size):
            batch = points[i:i + batch_size]
            await self._client.upsert(
                collection_name=collection,
                points=batch,
            )
            total += len(batch)

        logger.info("clauses_upserted", collection=collection, count=total)
        return total

    async def upsert_batch(
        self,
        collection: str,
        ids: list[str],
        texts: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict[str, Any]],
    ) -> int:
        """Alternative batch upsert interface."""
        points = [
            PointStruct(
                id=self._generate_uuid(id_),
                vector=emb,
                payload={"text": text, "metadata": meta, "original_id": id_},
            )
            for id_, text, emb, meta in zip(ids, texts, embeddings, metadatas)
        ]
        await self._client.upsert(collection_name=collection, points=points)
        return len(points)

    # ===========================================
    # Search
    # ===========================================

    async def dense_search(
        self,
        collection: str,
        query_vector: list[float],
        top_k: int = 5,
        score_threshold: float = 0.65,
        filter_: dict | None = None,
    ) -> list[RetrievalResult]:
        """Dense vector search only."""
        if not self._collections_initialized:
            await self.initialize()

        qdrant_filter = self._build_filter(filter_) if filter_ else None

        # Use query_points for local mode compatibility
        results = await self._client.query_points(
            collection_name=collection,
            query=query_vector,
            limit=top_k,
            score_threshold=score_threshold,
            query_filter=qdrant_filter,
            search_params=SearchParams(hnsw_ef=128),
            with_payload=True,
        )

        return [
            RetrievalResult(
                id=r.payload.get("original_id", str(r.id)),
                text=r.payload.get("text", ""),
                metadata=r.payload.get("metadata", {}),
                score=r.score,
                dense_score=r.score,
            )
            for r in results.points
        ]

    async def sparse_search(
        self,
        collection: str,
        query_text: str,
        top_k: int = 50,
        filter_: dict | None = None,
        query_vector: list[float] | None = None,
    ) -> list[RetrievalResult]:
        """
        Sparse search using vector similarity (as fallback for local mode).
        In production, this would use BM25/full-text search.
        """
        if not self._collections_initialized:
            await self.initialize()

        qdrant_filter = self._build_filter(filter_) if filter_ else None

        # For local mode, use vector search as sparse approximation
        # In production with remote Qdrant, this would use sparse vectors/BM25
        if query_vector is None:
            # Generate embedding for query text
            from procureflash.moss_client import get_moss_client
            moss = await get_moss_client()
            query_vector = await moss.embed_text(query_text)

        results = await self._client.query_points(
            collection_name=collection,
            query=query_vector,
            limit=top_k,
            query_filter=qdrant_filter,
            search_params=SearchParams(hnsw_ef=128),
            with_payload=True,
        )

        return [
            RetrievalResult(
                id=r.payload.get("original_id", str(r.id)),
                text=r.payload.get("text", ""),
                metadata=r.payload.get("metadata", {}),
                score=r.score,
                sparse_score=r.score,
            )
            for r in results.points
        ]

    async def hybrid_search(
        self,
        collection: str,
        query_text: str,
        query_vector: list[float],
        sparse_top_k: int = 50,
        dense_top_k: int = 5,
        sparse_weight: float = 0.3,
        dense_weight: float = 0.7,
        score_threshold: float = 0.65,
        filter_: dict | None = None,
    ) -> list[RetrievalResult]:
        """
        Hybrid search: sparse filter -> dense rerank.

        1. Sparse search to get candidate pool (top 50)
        2. Dense search on candidates for final ranking (top 5)
        """
        if not self._collections_initialized:
            await self.initialize()

        # Stage 1: Sparse retrieval (fast, broad)
        sparse_results = await self.sparse_search(
            collection=collection,
            query_text=query_text,
            top_k=sparse_top_k,
            filter_=filter_,
            query_vector=query_vector,
        )

        if not sparse_results:
            return []

        # Stage 2: Dense rerank on candidates
        # Need to use UUIDs for filtering, so we map original_id -> UUID
        candidate_uuids = [self._generate_uuid(r.id) for r in sparse_results]

        # Fetch vectors for candidates (or re-search with filter)
        dense_results = await self._client.query_points(
            collection_name=collection,
            query=query_vector,
            limit=dense_top_k,
            score_threshold=score_threshold,
            query_filter=Filter(
                should=[
                    FieldCondition(key="id", match=MatchValue(value=uid))
                    for uid in candidate_uuids
                ]
            ) if candidate_uuids else None,
            search_params=SearchParams(hnsw_ef=128),
            with_payload=True,
        )

        # Combine scores - map UUID back to original_id
        uuid_to_original = {self._generate_uuid(r.id): r.id for r in sparse_results}
        sparse_map = {r.id: r for r in sparse_results}
        combined = []

        for r in dense_results.points:
            original_id = uuid_to_original.get(str(r.id))
            if original_id:
                sparse_r = sparse_map.get(original_id)
                if sparse_r:
                    combined_score = (
                        sparse_weight * (sparse_r.sparse_score or 0) +
                        dense_weight * r.score
                    )
                    if combined_score >= score_threshold:
                        combined.append(RetrievalResult(
                            id=original_id,
                            text=r.payload.get("text", ""),
                            metadata=r.payload.get("metadata", {}),
                            score=combined_score,
                            sparse_score=sparse_r.sparse_score,
                            dense_score=r.score,
                        ))

        # Sort by combined score
        combined.sort(key=lambda x: x.score, reverse=True)
        return combined[:dense_top_k]

    def _build_filter(self, filter_: dict) -> Filter:
        """Build Qdrant filter from dict."""
        conditions = []
        for key, value in filter_.items():
            if isinstance(value, list):
                # Multiple values - should match any
                for v in value:
                    conditions.append(
                        FieldCondition(key=f"metadata.{key}", match=MatchValue(value=v))
                    )
            else:
                conditions.append(
                    FieldCondition(key=f"metadata.{key}", match=MatchValue(value=value))
                )
        return Filter(must=conditions) if conditions else None

    # ===========================================
    # Utilities
    # ===========================================

    async def get_collection_info(self, collection: str) -> dict[str, Any]:
        """Get collection statistics."""
        info = await self._client.get_collection(collection)
        # Handle different Qdrant client versions
        vectors_count = getattr(info, 'vectors_count', 0) or getattr(info, 'indexed_vectors_count', 0)
        points_count = getattr(info, 'points_count', 0) or getattr(info, 'indexed_points_count', 0)
        status = getattr(info, 'status', 'unknown')
        return {
            "name": collection,
            "vectors_count": vectors_count,
            "points_count": points_count,
            "status": status,
        }

    async def delete_collection(self, collection: str) -> bool:
        """Delete a collection."""
        await self._client.delete_collection(collection)
        return True

    async def scroll(
        self,
        collection: str,
        limit: int = 100,
        offset: int | None = None,
        filter_: dict | None = None,
    ) -> list[RetrievalResult]:
        """Scroll through collection points."""
        qdrant_filter = self._build_filter(filter_) if filter_ else None
        results, _ = await self._client.scroll(
            collection_name=collection,
            limit=limit,
            offset=offset,
            query_filter=qdrant_filter,
            with_payload=True,
            with_vectors=False,
        )
        return [
            RetrievalResult(
                id=r.payload.get("original_id", str(r.id)),
                text=r.payload.get("text", ""),
                metadata=r.payload.get("metadata", {}),
                score=1.0,
            )
            for r in results
        ]


# Global instance
_qdrant_client: QdrantRetrieval | None = None


async def get_qdrant_client() -> QdrantRetrieval:
    """Get or create global Qdrant client."""
    global _qdrant_client
    if _qdrant_client is None:
        _qdrant_client = QdrantRetrieval()
        await _qdrant_client.initialize()
    return _qdrant_client