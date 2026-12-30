"""Process-local batch tracking for a single API worker."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from threading import Lock
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.indexing import index_photo


class BatchError(BaseModel):
    url: str
    error: str


class BatchStatus(BaseModel):
    batch_id: str
    total: int
    status: Literal["queued", "processing", "completed", "failed"] = "queued"
    processed: int = 0
    successful: int = 0
    failed: int = 0
    progress_percent: float = 0
    errors: list[BatchError] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None


_storage: dict[str, BatchStatus] = {}
_lock = Lock()
_workers = ThreadPoolExecutor(max_workers=5)


def enqueue(batch_id: str, total: int):
    with _lock:
        if batch_id in _storage:
            raise HTTPException(400, "Batch ID já existe")
        _storage[batch_id] = BatchStatus(batch_id=batch_id, total=total)


def lookup(batch_id: str):
    with _lock:
        if batch_id not in _storage:
            raise HTTPException(404, "Batch não encontrado")
        return _storage[batch_id].model_copy(deep=True)


def recent(limit: int):
    with _lock:
        return {
            "batches": [
                batch.model_copy(deep=True)
                for batch in list(reversed(_storage.values()))[:limit]
            ],
            "total": len(_storage),
        }


def process(batch_id: str, urls: list[str]):
    with _lock:
        batch = _storage[batch_id]
        batch.status = "processing"
    try:
        futures = {_workers.submit(index_photo, url): url for url in urls}
        for future in as_completed(futures):
            error = future.exception()
            with _lock:
                batch.processed += 1
                if error is None:
                    batch.successful += 1
                else:
                    batch.failed += 1
                    if len(batch.errors) < 100:
                        detail = (
                            error.detail
                            if isinstance(error, HTTPException)
                            else "Erro ao indexar imagem"
                        )
                        batch.errors.append(
                            BatchError(url=futures[future], error=detail)
                        )
                batch.progress_percent = round(100 * batch.processed / batch.total, 2)
    finally:
        with _lock:
            batch.status = "completed" if batch.processed == batch.total else "failed"
            batch.completed_at = datetime.now(UTC)
