from fastapi import FastAPI, File, UploadFile, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from supabase import create_client
import requests
from io import BytesIO
import numpy as np
from PIL import Image
import insightface
import cv2
import os
from dotenv import load_dotenv
from typing import List, Dict, Optional
from threading import Lock
from pillow_heif import register_heif_opener
import uuid
import asyncio
from datetime import datetime
import aiohttp

# Registrar suporte para HEIC/HEIF
register_heif_opener()

# Carregar variáveis de ambiente
load_dotenv()

app = FastAPI()

# Configurar CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],  # Em produção, especifique os domínios permitidos
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# CONFIG Supabase
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# ============================================
# SISTEMA DE TRACKING DE BATCHES
# ============================================
# Armazenamento em memória para tracking de batches
# Em produção, considere usar Redis ou PostgreSQL
batch_storage: Dict[str, Dict] = {}
batch_storage_lock = Lock()

# ============================================
# MODELOS PYDANTIC PARA BULK INDEXING
# ============================================
class BulkIndexRequest(BaseModel):
    urls: List[str] = Field(..., min_items=1, description="Lista de URLs de imagens para indexar")
    batch_id: Optional[str] = Field(None, description="ID opcional do batch. Se não fornecido, será gerado automaticamente")

class BulkIndexResponse(BaseModel):
    batch_id: str
    status: str
    total: int
    message: str

class BatchError(BaseModel):
    url: str
    error: str

class BatchStatusResponse(BaseModel):
    batch_id: str
    status: str  # "processing", "completed", "failed"
    total: int
    processed: int
    successful: int
    failed: int
    progress_percent: float
    errors: List[BatchError]
    started_at: str
    completed_at: Optional[str] = None

_supabase = None
_supabase_lock = Lock()


def get_supabase():
    global _supabase
    if _supabase is not None:
        return _supabase

    if not SUPABASE_URL or not SUPABASE_KEY:
        raise HTTPException(
            status_code=500,
            detail="Supabase não configurado (defina SUPABASE_URL e SUPABASE_KEY nas variáveis de ambiente).",
        )

    with _supabase_lock:
        if _supabase is None:
            _supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _supabase

_model = None
_model_lock = Lock()


def get_face_model():
    global _model
    if _model is not None:
        return _model

    with _model_lock:
        if _model is None:
            model = insightface.app.FaceAnalysis(
                name="buffalo_l",
                providers=["CPUExecutionProvider"],
            )
            model.prepare(ctx_id=0)
            _model = model
    return _model


@app.get("/")
def root():
    return {"status": "ok"}


@app.get("/health")
def health():
    return {"status": "healthy"}

# Modelo para receber URL de imagem
class ImageItem(BaseModel):
    url: str

class EmbeddingQuery(BaseModel):
    embedding: List[float] = Field(min_length=512, max_length=512)
    limit: int = Field(default=5, ge=1, le=100)

# Converter UploadFile → np.ndarray (imagem OpenCV)
def read_image(file: UploadFile):
    image = Image.open(file.file).convert("RGB")
    return cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)

@app.post("/extract-embedding")
async def extract_embedding(image: UploadFile = File(...)):
    img = read_image(image)

    model = get_face_model()
    faces = model.get(img)

    if len(faces) == 0:
        return {"error": "Nenhum rosto encontrado"}

    # Pega o primeiro rosto identificado
    embedding_vector = faces[0].embedding.tolist()

    return {
        "embedding": embedding_vector,
        "dim": len(embedding_vector)
    }

@app.post("/index-image")
async def index_image(item: ImageItem):
    # Baixar imagem
    response = requests.get(item.url)
    if response.status_code != 200:
        return {"error": "Erro ao baixar imagem"}

    img_bytes = response.content
    img = Image.open(BytesIO(img_bytes)).convert("RGB")
    img = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)

    # Extrair embedding
    model = get_face_model()
    faces = model.get(img)
    if len(faces) == 0:
        return {"error": "Nenhum rosto encontrado nesta imagem"}

    # Indexar TODOS os rostos encontrados na imagem
    supabase = get_supabase()
    indexed_count = 0
    
    for face in faces:
        embedding_vector = face.embedding.tolist()
        supabase.table("face_embeddings").insert({
            "image_url": item.url,
            "embedding": embedding_vector
        }).execute()
        indexed_count += 1

    return {
        "status": "ok",
        "faces_indexed": indexed_count,
        "embedding_dim": len(faces[0].embedding.tolist())
    }


# Require a calibrated cutoff before serving searches.
THRESHOLD = float(os.environ["MAX_COSINE_DISTANCE"])
if not 0 < THRESHOLD < 2:
    raise ValueError("MAX_COSINE_DISTANCE must be between 0 and 2, exclusive")

@app.post("/search")
async def search_similar_faces(payload: EmbeddingQuery):
    embedding = payload.embedding
    limit = payload.limit

    supabase = get_supabase()
    result = supabase.rpc("match_faces", {
        "query_embedding": embedding,
        "match_threshold": THRESHOLD,
        "match_count": limit
    }).execute()

    return {
        "threshold": THRESHOLD,
        "results": result.data
    }


# ============================================
# FUNÇÕES AUXILIARES PARA BULK INDEXING
# ============================================

def get_batch_status(batch_id: str) -> Optional[Dict]:
    """Recupera o status de um batch"""
    with batch_storage_lock:
        return batch_storage.get(batch_id)

def update_batch_status(batch_id: str, updates: Dict):
    """Atualiza o status de um batch"""
    with batch_storage_lock:
        if batch_id in batch_storage:
            batch_storage[batch_id].update(updates)

async def process_single_url(session: aiohttp.ClientSession, url: str, batch_id: str) -> Dict:
    """
    Processa uma única URL: baixa imagem, extrai embeddings, indexa no Supabase
    Retorna dict com resultado (success/error)
    """
    try:
        # Baixar imagem
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as response:
            if response.status != 200:
                return {"url": url, "status": "error", "error": f"HTTP {response.status}"}
            
            img_bytes = await response.read()
        
        # Processar imagem (sincronamente)
        img = Image.open(BytesIO(img_bytes)).convert("RGB")
        img_cv = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        
        # Extrair embeddings
        model = get_face_model()
        faces = model.get(img_cv)
        
        if len(faces) == 0:
            return {"url": url, "status": "error", "error": "Nenhum rosto encontrado"}
        
        # Indexar TODOS os rostos no Supabase
        supabase = get_supabase()
        faces_indexed = 0
        
        for face in faces:
            embedding_vector = face.embedding.tolist()
            supabase.table("face_embeddings").insert({
                "image_url": url,
                "embedding": embedding_vector
            }).execute()
            faces_indexed += 1
        
        return {
            "url": url, 
            "status": "success", 
            "faces_indexed": faces_indexed
        }
        
    except Exception as e:
        return {
            "url": url,
            "status": "error",
            "error": f"{type(e).__name__}: {str(e)}"
        }

async def process_batch_background(batch_id: str, urls: List[str], concurrency: int = 5):
    """
    Processa um batch de URLs em background
    Processa múltiplas URLs em paralelo usando asyncio
    """
    try:
        # Atualizar status para processing
        update_batch_status(batch_id, {
            "status": "processing",
            "started_at": datetime.utcnow().isoformat()
        })
        
        # Processar URLs em lotes paralelos
        connector = aiohttp.TCPConnector(limit=concurrency)
        timeout = aiohttp.ClientTimeout(total=60)
        
        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
            # Criar tarefas para todas as URLs
            tasks = []
            for url in urls:
                task = process_single_url(session, url, batch_id)
                tasks.append(task)
            
            # Processar em lotes
            batch_data = get_batch_status(batch_id)
            processed = 0
            successful = 0
            failed = 0
            errors = []
            
            # Executar em grupos de 'concurrency' por vez
            for i in range(0, len(tasks), concurrency):
                batch_tasks = tasks[i:i+concurrency]
                results = await asyncio.gather(*batch_tasks, return_exceptions=True)
                
                for result in results:
                    processed += 1
                    
                    if isinstance(result, Exception):
                        failed += 1
                        errors.append({
                            "url": "unknown",
                            "error": f"Exception: {str(result)}"
                        })
                    elif result.get("status") == "success":
                        successful += 1
                    else:
                        failed += 1
                        errors.append({
                            "url": result.get("url", "unknown"),
                            "error": result.get("error", "Unknown error")
                        })
                    
                    # Atualizar progresso
                    progress_percent = (processed / len(urls)) * 100
                    update_batch_status(batch_id, {
                        "processed": processed,
                        "successful": successful,
                        "failed": failed,
                        "progress_percent": round(progress_percent, 2),
                        "errors": errors[:100]  # Limitar a 100 erros
                    })
        
        # Marcar como concluído
        update_batch_status(batch_id, {
            "status": "completed",
            "completed_at": datetime.utcnow().isoformat()
        })
        
    except Exception as e:
        # Marcar como falhou
        update_batch_status(batch_id, {
            "status": "failed",
            "completed_at": datetime.utcnow().isoformat(),
            "errors": [{
                "url": "batch",
                "error": f"Batch processing failed: {str(e)}"
            }]
        })


# ============================================
# ENDPOINTS DE BULK INDEXING
# ============================================

@app.post("/bulk-index", response_model=BulkIndexResponse)
async def bulk_index(request: BulkIndexRequest, background_tasks: BackgroundTasks):
    """
    Inicia processamento em background de múltiplas URLs
    Retorna imediatamente com batch_id para tracking
    """
    # Gerar ou usar batch_id fornecido
    batch_id = request.batch_id or str(uuid.uuid4())
    
    # Verificar se batch_id já existe
    if get_batch_status(batch_id):
        raise HTTPException(status_code=400, detail=f"Batch ID '{batch_id}' já existe")
    
    # Criar registro inicial do batch
    with batch_storage_lock:
        batch_storage[batch_id] = {
            "batch_id": batch_id,
            "status": "queued",
            "total": len(request.urls),
            "processed": 0,
            "successful": 0,
            "failed": 0,
            "progress_percent": 0.0,
            "errors": [],
            "started_at": datetime.utcnow().isoformat(),
            "completed_at": None,
            "urls": request.urls
        }
    
    # Adicionar tarefa em background
    background_tasks.add_task(process_batch_background, batch_id, request.urls)
    
    return BulkIndexResponse(
        batch_id=batch_id,
        status="queued",
        total=len(request.urls),
        message=f"Batch criado com sucesso. {len(request.urls)} imagens serão processadas em background."
    )


@app.get("/bulk-index/{batch_id}", response_model=BatchStatusResponse)
async def get_bulk_index_status(batch_id: str):
    """
    Retorna o status atual de um batch em processamento
    """
    batch_data = get_batch_status(batch_id)
    
    if not batch_data:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' não encontrado")
    
    return BatchStatusResponse(
        batch_id=batch_data["batch_id"],
        status=batch_data["status"],
        total=batch_data["total"],
        processed=batch_data["processed"],
        successful=batch_data["successful"],
        failed=batch_data["failed"],
        progress_percent=batch_data["progress_percent"],
        errors=[BatchError(**e) for e in batch_data["errors"]],
        started_at=batch_data["started_at"],
        completed_at=batch_data.get("completed_at")
    )


@app.get("/bulk-index")
async def list_batches(limit: int = 20):
    """
    Lista todos os batches (útil para debug)
    """
    with batch_storage_lock:
        batches = list(batch_storage.values())
        # Ordenar por data de início (mais recente primeiro)
        batches.sort(key=lambda x: x["started_at"], reverse=True)
        return {"batches": batches[:limit], "total": len(batches)}