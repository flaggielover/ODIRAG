from __future__ import annotations

import anyio

from app.repositories.indexing import IndexRepository
from app.runtime import ApplicationRuntime
from app.services.bm25 import BM25RebuildService


async def rebuild_runtime_bm25(repository: IndexRepository, runtime: ApplicationRuntime) -> None:
    """Replace the in-process index first, then atomically persist its restart snapshot.

    The in-process index is swapped first so this process serves what the
    database says is indexed even if the snapshot write fails; a failed write
    leaves the previous snapshot intact (``BM25Index.save`` is atomic) and the
    error propagates to the caller.

    Rebuilds in one process are serialised: without the lock, a rebuild that
    read the chunks first but finished building last would swap in (and
    persist) an index older than the database.
    """
    async with runtime.bm25_rebuild_lock:
        index = await BM25RebuildService(
            repository,
            embedding=runtime.embedding_spec,
            chunking_signature=runtime.chunking_signature,
        ).build_index()
        runtime.bm25_index = index
        await anyio.to_thread.run_sync(index.save, runtime.bm25_snapshot_path)


async def invalidate_document_retrieval(
    document_id: int,
    repository: IndexRepository,
    runtime: ApplicationRuntime,
) -> None:
    """Remove all current and historic vector points before excluding a stale document."""
    point_ids = await repository.vector_point_ids_for_document(document_id)
    if point_ids:
        await runtime.vector_store.delete(sorted(point_ids))
    await repository.set_chunk_vector_status(document_id, "stale")
    await repository.commit()
    await rebuild_runtime_bm25(repository, runtime)
