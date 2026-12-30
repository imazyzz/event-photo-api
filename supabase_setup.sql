-- Bootstrap for a new Supabase project with bigint photo identifiers.
begin;
create extension if not exists vector;

create table if not exists public.face_embeddings (
  id bigserial primary key,
  image_url text not null,
  embedding vector(512) not null,
  created_at timestamptz not null default now()
);

alter table public.face_embeddings enable row level security;
revoke all on public.face_embeddings from anon, authenticated;
grant select, insert on public.face_embeddings to service_role;
grant usage on sequence public.face_embeddings_id_seq to service_role;

-- Exact ranking keeps small collections searchable from the first insert.
create or replace function public.match_faces(
  query_embedding vector(512),
  match_threshold float,
  match_count int
)
returns table (id bigint, image_url text, distance float)
language sql stable security invoker
as $$
  select f.id, f.image_url, f.embedding <=> query_embedding as distance
  from public.face_embeddings as f
  where (f.embedding <=> query_embedding) <= match_threshold
  order by distance, f.id
  limit least(match_count, 100);
$$;

revoke execute on function public.match_faces(vector, float, int) from public, anon, authenticated;
grant execute on function public.match_faces(vector, float, int) to service_role;
commit;
