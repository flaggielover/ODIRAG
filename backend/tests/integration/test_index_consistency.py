"""Database ↔ BM25 ↔ vector drift through the real indexing pipeline.

The vector store is the in-memory implementation (simulated Qdrant); the
database is the test database (SQLite, or PostgreSQL when
ODIRAG_TEST_POSTGRES_URL is set).
"""

from __future__ import annotations

import uuid

from app.cache import InMemoryEmbeddingCache
from app.chunking import ChunkingConfig, HeadingAwareChunker
from app.corpus import EmbeddingSpec, IndexConsistencyMonitor, check_consistency, database_manifest
from app.embedding import DeterministicEmbeddingProvider, EmbeddingBatcher
from app.models import Document, Source, SourceColumn
from app.repositories.indexing import IndexRepository
from app.services.bm25 import BM25RebuildService
from app.services.indexing import IndexingService
from app.vector_store import InMemoryVectorStore


async def test_reindex_without_bm25_rebuild_is_detected_offline_and_per_request(app) -> None:
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="consistency-source",
            name="Consistency source",
            domain="consistency.gov",
            homepage_url="https://consistency.gov/",
            official_status="official",
        )
        column = SourceColumn(
            source=source,
            column_key="policies",
            column_name="Policies",
            column_url="https://consistency.gov/policies",
            request_interval_seconds=0,
        )
        document = Document(
            document_id=str(uuid.uuid4()),
            source=source,
            source_column=column,
            title="研发补助政策",
            source_url="https://consistency.gov/policies/1",
            content="# 申报条件\n\n企业应依法注册。" * 6
            + "\n\n# 支持措施\n\n研发投入可获补助。" * 6,
            word_count=120,
            final_status="approved",
            index_status="pending",
            version=1,
        )
        session.add(document)
        await session.commit()
        await session.refresh(document)

        provider = DeterministicEmbeddingProvider(dimensions=8)
        spec = EmbeddingSpec(provider.model_name, "test-v1", 8)
        store = InMemoryVectorStore()
        repository = IndexRepository(session)
        indexing = IndexingService(
            repository,
            HeadingAwareChunker(
                ChunkingConfig(target_chars=80, min_chars=20, max_chars=120, overlap_chars=10)
            ),
            EmbeddingBatcher(provider, InMemoryEmbeddingCache(), batch_size=4),
            store,
            dimensions=8,
            embedding_version="test-v1",
        )
        rebuild = BM25RebuildService(repository, embedding=spec, chunking_signature="k1")

        await indexing.index_document(document.id)
        bm25 = await rebuild.build_index()
        expected = database_manifest(
            await repository.list_indexed_chunks(), embedding=spec, chunking_signature="k1"
        )
        points = await store.list_point_summaries()
        assert points and all(point.embedding_version == "test-v1" for point in points)
        assert all(point.embedding_model == provider.model_name for point in points)
        in_sync = check_consistency(
            expected, bm25=bm25.manifest(), vector_points=points, expected_embedding=spec
        )
        assert in_sync.consistent, in_sync.as_dict()
        assert expected.fingerprint == bm25.manifest().fingerprint

        # A new version is indexed (database + vectors) but this process keeps
        # its old BM25 index: the multi-process staleness of audit R-06.
        document.version = 2
        document.content = "# 新版本\n\n研发补助标准调整为新的比例。" * 6
        document.index_status = "stale"
        await session.commit()
        await indexing.index_document(document.id)

        current = database_manifest(
            await repository.list_indexed_chunks(), embedding=spec, chunking_signature="k1"
        )
        drift = check_consistency(
            current,
            bm25=bm25.manifest(),
            vector_points=await store.list_point_summaries(),
            expected_embedding=spec,
        )
        assert not drift.consistent
        assert drift.database_vs_vector is not None and drift.database_vs_vector.empty
        assert drift.database_vs_bm25 is not None
        assert drift.database_vs_bm25.modified_documents == (document.document_id,)

        query_vector = await provider.embed_query("研发补助标准")
        hits = await store.search(query_vector, 5)
        observation = IndexConsistencyMonitor(
            expected_embedding_model=spec.model, expected_embedding_version=spec.version
        ).observe(hits, bm25)
        assert observation.inconsistent

        refreshed = await rebuild.build_index()
        healed = check_consistency(
            current,
            bm25=refreshed.manifest(),
            vector_points=await store.list_point_summaries(),
            expected_embedding=spec,
        )
        assert healed.consistent, healed.as_dict()
