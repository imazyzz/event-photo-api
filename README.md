# Event Photo API

[![Tests](https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml/badge.svg)](https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml)

Encontre fotos de um evento a partir de uma imagem de referência. A API usa FastAPI, InsightFace em CPU e PostgreSQL com pgvector no Supabase.

Uma foto de grupo gera um vetor de 512 dimensões por rosto. A busca compara o vetor de referência com os vetores salvos e ordena os candidatos pela distância de cosseno. Quanto menor a distância, maior a semelhança. A mesma foto pode aparecer várias vezes.

## Experimente localmente

Use Python 3.12 e um compilador C++ para instalar o InsightFace. Na raiz do projeto, execute:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
uvicorn main:app --host 127.0.0.1 --port 8000
```

Abra a [documentação interativa](http://127.0.0.1:8000/docs). Os testes usam imagens geradas em memória e simulam a rede, o modelo e o banco. Você pode executar a suíte e consultar a saúde da API sem credenciais.

```sh
curl http://127.0.0.1:8000/health
# {"status":"healthy"}
```

Para usar Docker, execute `docker build -t event-photo-api .` e `docker run --rm -p 127.0.0.1:8000:8000 --env-file .env event-photo-api` após configurar o ambiente.

## Indexe e consulte uma coleção

1. Crie um projeto de teste no Supabase e execute [supabase_setup.sql](supabase_setup.sql) no SQL Editor. O script usa IDs bigint, ativa RLS e limita o acesso à API de servidor.
2. Copie `.env.example` para `.env`. Preencha `SUPABASE_URL` e `SUPABASE_KEY` com a URL do projeto e a chave de servidor com papel `service_role`. Guarde a chave apenas no backend.
3. Defina `IMAGE_ORIGIN` com a origem HTTPS de um servidor de fotos sob seu controle, sem caminho. Use URLs permanentes, sem parâmetros, credenciais ou redirecionamentos. A API armazena e retorna essas URLs.
4. Defina `MAX_COSINE_DISTANCE` com um valor entre 0 e 2, excluindo os extremos. Calibre o corte com pares rotulados de pessoas iguais e diferentes. Meça falsos positivos e rostos perdidos antes de escolher o valor. Reinicie a API após editar o arquivo.

O primeiro uso do modelo baixa os pesos de `buffalo_l`. Use uma foto de referência com um único rosto. O exemplo abaixo usa Bash, curl e jq. Substitua a URL pela de uma foto autorizada da sua coleção.

```bash
set -eo pipefail
api=http://127.0.0.1:8000
curl -fsS "$api/index-image" -H 'Content-Type: application/json' \
  -d '{"url":"https://photos.example.org/group.jpg"}'

curl -fsS "$api/extract-embedding" -F image=@reference.jpg \
  | jq '{embedding, limit: 5}' \
  | curl -fsS "$api/search" -H 'Content-Type: application/json' --data-binary @-
```

## Como o código funciona

| Componente | Responsabilidade |
| --- | --- |
| [main.py](main.py) | Rotas, contratos de entrada e parâmetros da busca |
| [app/images.py](app/images.py) | Origem permitida, download, orientação EXIF e conversão para BGR |
| [app/indexing.py](app/indexing.py) | Inicialização sob demanda, inferência e inserção de todos os rostos de uma foto em uma transação |
| [app/batches.py](app/batches.py) | Fila em memória, cinco threads compartilhadas e progresso por foto |
| [supabase_setup.sql](supabase_setup.sql) | Busca exata por distância de cosseno e desempate por ID |

### Indexação em lote

Envie até 500 URLs por chamada a `POST /bulk-index`.

```json
{
  "batch_id": "demo",
  "urls": ["https://photos.example.org/a.jpg", "https://photos.example.org/b.jpg"]
}
```

Consulte `GET /bulk-index/demo` para acompanhar o progresso ou `GET /bulk-index?limit=10` para listar os lotes recentes. Um lote concluído pode conter falhas. Confira `failed` e `errors` antes de reenviar as fotos. O histórico registra até 100 erros por lote. Reindexar uma foto cria novos registros.

## Limites de uso

- Execute localmente com um único processo. Reiniciar apaga o histórico de lotes. O banco preserva os vetores.
- A API atende uma coleção compartilhada, sem autenticação. Para hospedagem, implemente autorização por coleção, retenção e exclusão de dados biométricos. Use imagens com consentimento e revise os candidatos manualmente.
- Aceita JPEG, PNG, WebP e HEIF de até 10 MiB e 24 megapixels. Limite o corpo da requisição também no proxy, antes do processamento multipart.
- Os pesos pré-treinados têm termos próprios para pesquisa não comercial. Consulte a [licença dos modelos InsightFace](https://github.com/deepinsight/insightface/blob/master/python-package/docs/model_zoo.md).

## Licença

O código deste projeto está disponível sob a [licença MIT](LICENSE).
