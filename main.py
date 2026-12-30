import os
from typing import Annotated
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, UploadFile
from pydantic import AfterValidator, BaseModel, Field, FiniteFloat

from app import batches, images, indexing

load_dotenv()
app = FastAPI(
    title="Event Photo API",
    description="Indexação e busca de fotos por distância de cosseno.",
)

PhotoURL = Annotated[str, Field(max_length=2048), AfterValidator(images.validate_url)]


class ImageItem(BaseModel):
    url: PhotoURL


class BulkIndexRequest(BaseModel):
    urls: list[PhotoURL] = Field(min_length=1, max_length=500)
    batch_id: str | None = Field(None, pattern=r"^[a-zA-Z0-9_.-]{1,128}$")


class EmbeddingQuery(BaseModel):
    embedding: list[FiniteFloat] = Field(min_length=512, max_length=512)
    limit: int = Field(default=5, ge=1, le=100)


@app.get("/")
def root():
    return {"status": "ok"}


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/extract-embedding")
def extract_embedding(image: UploadFile):
    """Extrai o vetor do primeiro rosto detectado."""
    if image.size is None or image.size > images.MAX_BYTES:
        raise HTTPException(413, "Imagem excede 10 MiB")
    vector = indexing.embeddings(images.decode(image.file))[0]
    return {"embedding": vector, "dim": len(vector)}


@app.post("/index-image")
def index_image(item: ImageItem):
    """Salva todos os rostos da foto em uma única operação."""
    return indexing.index_photo(item.url)


@app.post("/search")
def search_similar_faces(payload: EmbeddingQuery):
    """Retorna candidatos em ordem crescente de distância."""
    try:
        threshold = float(os.getenv("MAX_COSINE_DISTANCE", ""))
    except ValueError:
        threshold = 0
    if not 0 < threshold < 2:
        raise HTTPException(503, "Configure MAX_COSINE_DISTANCE entre 0 e 2")
    if not any(payload.embedding):
        raise HTTPException(422, "O vetor precisa ter norma positiva")
    result = (
        indexing.get_supabase()
        .rpc(
            "match_faces",
            {
                "query_embedding": payload.embedding,
                "match_threshold": threshold,
                "match_count": payload.limit,
            },
        )
        .execute()
    )
    return {"threshold": threshold, "results": result.data}


@app.post("/bulk-index")
def bulk_index(request: BulkIndexRequest, background_tasks: BackgroundTasks):
    """Agenda um lote para processamento em segundo plano."""
    batch_id = request.batch_id or str(uuid4())
    total = len(request.urls)
    batches.enqueue(batch_id, total)
    background_tasks.add_task(batches.process, batch_id, request.urls)
    return {
        "batch_id": batch_id,
        "status": "queued",
        "total": total,
        "message": f"Batch criado com sucesso. {total} imagens serão processadas em background.",
    }


@app.get("/bulk-index/{batch_id}")
def get_bulk_index_status(batch_id: str) -> batches.BatchStatus:
    return batches.lookup(batch_id)


@app.get("/bulk-index")
def list_batches(limit: int = Query(20, ge=1, le=100)):
    return batches.recent(limit)
