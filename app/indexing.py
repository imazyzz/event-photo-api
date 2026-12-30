import os
from threading import Lock

from fastapi import HTTPException
from supabase import create_client

from app.images import download

_supabase = None
_supabase_lock = Lock()
_model = None
_model_lock = Lock()


def get_supabase():
    global _supabase
    with _supabase_lock:
        if _supabase is None:
            url = os.getenv("SUPABASE_URL")
            key = os.getenv("SUPABASE_KEY")
            if not url or not key:
                raise HTTPException(503, "Supabase não configurado")
            _supabase = create_client(url, key)
    return _supabase


def get_face_model():
    global _model
    with _model_lock:
        if _model is None:
            from insightface.app import FaceAnalysis

            model = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
            model.prepare(ctx_id=0)
            _model = model
    return _model


def embeddings(image):
    faces = get_face_model().get(image)
    if not faces:
        raise HTTPException(422, "Nenhum rosto encontrado")
    return [face.embedding.tolist() for face in faces]


def index_photo(url: str):
    vectors = embeddings(download(url))
    rows = [{"image_url": url, "embedding": vector} for vector in vectors]
    get_supabase().table("face_embeddings").insert(rows).execute()
    return {
        "status": "ok",
        "faces_indexed": len(rows),
        "embedding_dim": len(vectors[0]),
    }
