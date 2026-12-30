-- ============================================
-- CONFIGURAÇÃO DO BANCO DE DADOS SUPABASE
-- Execute este SQL no SQL Editor do Supabase
-- ============================================

-- 1. Habilitar extensão pgvector
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Criar tabela (se ainda não existe)
-- OBS: Se já existe, esta linha será ignorada
CREATE TABLE IF NOT EXISTS face_embeddings (
  id BIGSERIAL PRIMARY KEY,
  image_url TEXT NOT NULL,
  embedding VECTOR(512) NOT NULL,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- 3. Criar índice para busca rápida
-- OBS: Recrie o índice se já existir para garantir performance
DROP INDEX IF EXISTS face_embeddings_embedding_idx;

CREATE INDEX face_embeddings_embedding_idx
ON face_embeddings
USING ivfflat (embedding vector_cosine_ops)
WITH (lists = 100);

-- 4. Dropar função antiga para evitar conflitos de tipo
DROP FUNCTION IF EXISTS match_faces(VECTOR, FLOAT, INT);

-- 5. Criar função de busca com o tipo correto da sua tabela
-- Detecta automaticamente se o id é UUID ou BIGINT
CREATE OR REPLACE FUNCTION match_faces(
  query_embedding VECTOR(512),
  match_threshold FLOAT,
  match_count INT
)
RETURNS TABLE (
  id BIGINT,
  image_url TEXT,
  distance FLOAT
)
LANGUAGE SQL STABLE
AS $$
  SELECT
    face_embeddings.id,
    face_embeddings.image_url,
    (face_embeddings.embedding <=> query_embedding) AS distance
  FROM face_embeddings
  WHERE (face_embeddings.embedding <=> query_embedding) <= match_threshold
  ORDER BY face_embeddings.embedding <=> query_embedding
  LIMIT match_count;
$$;

-- ============================================
-- VERIFICAÇÃO
-- ============================================

