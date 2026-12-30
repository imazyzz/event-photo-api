![Event Photo API](docs/images/event-photo-api.jpg)

# Event Photo API

<p align="center">
  <a href="https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml"><img alt="Testes" src="https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3767A8?style=flat-square&amp;logo=python&amp;logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-006F65?style=flat-square&amp;logo=fastapi&amp;logoColor=white">
  <img alt="PostgreSQL com pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-336791?style=flat-square&amp;logo=postgresql&amp;logoColor=white">
  <a href="LICENSE"><img alt="Licença MIT" src="https://img.shields.io/badge/licen%C3%A7a-MIT-875A32?style=flat-square"></a>
</p>

**Em quais fotos do evento eu apareço?** A Event Photo API permite buscar no álbum usando uma foto de referência. Uma foto de grupo com cinco rostos detectados entra na busca por qualquer um dos cinco. A API retorna as fotos candidatas em ordem de semelhança para revisão.

[Ver demonstração](#um-lote-com-falha-parcial) · [Rodar localmente](#experimente-localmente) · [Consultar uma coleção](#da-foto-de-grupo-à-busca) · [Explorar os testes](tests/test_api.py)

## Um lote com falha parcial

O lote recebe um PNG válido e um arquivo inválido. A API indexa o primeiro e registra o erro do segundo. Com a URL que falhou, o cliente pode reenviar só o arquivo corrigido.

![Lote demo concluído com dois arquivos processados, um sucesso e uma falha por formato inválido](docs/images/demo.png)

*Recorte da resposta de um teste local com rede, modelo e banco simulados. A capa é uma ilustração gerada por IA.*

O campo `status: completed` indica que a API processou todas as URLs. Confira `failed` e `errors` para identificar as falhas. Isso evita duplicatas ao tentar de novo, pois reindexar uma foto cria novos registros.

## Como a busca funciona

```mermaid
flowchart LR
    A["Fotos do evento"] --> B["InsightFace · CPU<br/>Todos os rostos"]
    B --> C[("Supabase · pgvector<br/>Um vetor por rosto")]
    D["Foto de referência"] --> E["InsightFace · CPU<br/>Primeiro rosto"]
    E --> F["Busca por distância de cosseno"]
    C --> F
    F --> G["Fotos candidatas"]
```

**Indexação.** A API valida a origem da imagem, corrige a orientação EXIF e converte as cores para BGR. O InsightFace gera um vetor de 512 dimensões por rosto. Uma única operação grava todos os vetores da foto e a URL de origem no PostgreSQL.

**Busca.** O cliente envia o vetor de referência. A função SQL `match_faces` compara esse vetor com os da coleção, aplica o limite de distância e ordena os resultados. Quanto menor a distância de cosseno, maior a semelhança. A mesma foto pode aparecer mais de uma vez porque a consulta classifica rostos.

| Decisão | Onde conferir |
| --- | --- |
| Validar a origem antes do download e limitar bytes e pixels | [app/images.py](app/images.py) |
| Compartilhar o modelo e a rotina de indexação entre fotos avulsas e lotes | [app/indexing.py](app/indexing.py) |
| Processar até cinco fotos em paralelo e atualizar o progresso a cada conclusão | [app/batches.py](app/batches.py) |
| Validar as entradas e exigir um limite de distância calibrado | [main.py](main.py) |
| Fazer busca exata com pgvector e desempatar por ID | [supabase_setup.sql](supabase_setup.sql) |

## Experimente localmente

Com Python 3.12 e um compilador C++ para instalar o InsightFace, execute na raiz do projeto:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
uvicorn main:app --host 127.0.0.1 --port 8000
```

A [suíte de testes](tests/test_api.py) gera imagens em memória e simula a rede, o modelo e o banco. Dá para conferir a inserção de vários rostos, a rejeição de URLs externas e o tratamento de falhas em lote sem credenciais.

Abra a [documentação interativa](http://127.0.0.1:8000/docs) ou consulte a saúde da API em outro terminal.

```sh
curl http://127.0.0.1:8000/health
# {"status":"healthy"}
```

## Da foto de grupo à busca

### 1. Configure a coleção

Crie um projeto de teste no Supabase e execute [supabase_setup.sql](supabase_setup.sql) no SQL Editor. O script cria a tabela com IDs `bigint`, ativa RLS e restringe a consulta ao papel de servidor. Copie [.env.example](.env.example) para `.env` e preencha as variáveis.

| Variável | Valor |
| --- | --- |
| `SUPABASE_URL` | URL do projeto Supabase |
| `SUPABASE_KEY` | Chave de servidor com papel `service_role`. Mantenha a chave apenas no backend. |
| `IMAGE_ORIGIN` | Origem HTTPS de um servidor de fotos sob seu controle, sem caminho. A API armazena e retorna as URLs. Use links permanentes, sem parâmetros, credenciais ou redirecionamentos. |
| `MAX_COSINE_DISTANCE` | Distância máxima aceita, entre 0 e 2, excluindo os extremos. Calibre com pares rotulados da mesma pessoa e de pessoas diferentes. Meça falsos positivos e rostos perdidos antes de escolher o corte. |

Reinicie a API após editar o arquivo. Se preferir Docker, use os comandos abaixo.

```sh
docker build -t event-photo-api .
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env event-photo-api
```

### 2. Indexe uma foto e procure um rosto

O primeiro uso do InsightFace baixa os pesos de `buffalo_l`. Para testar com Bash, curl e jq, substitua a URL pela de uma foto autorizada da coleção. Salve uma imagem de referência com um único rosto em `reference.jpg`. A rota de extração usa o primeiro rosto detectado.

```bash
set -eo pipefail
api=http://127.0.0.1:8000
curl -fsS "$api/index-image" -H 'Content-Type: application/json' \
  -d '{"url":"https://photos.example.org/group.jpg"}'

curl -fsS "$api/extract-embedding" -F image=@reference.jpg \
  | jq '{embedding, limit: 5}' \
  | curl -fsS "$api/search" -H 'Content-Type: application/json' --data-binary @-
```

O primeiro comando retorna `faces_indexed`, a quantidade de rostos salvos. A busca devolve o corte aplicado em `threshold` e até cinco candidatos em `results`. Cada candidato traz `id`, `image_url` e `distance`.

### 3. Acompanhe um lote

Para enviar até 500 URLs de uma vez, use `POST /bulk-index`. Substitua os links de exemplo por fotos da origem configurada.

```json
{
  "batch_id": "demo",
  "urls": ["https://photos.example.org/a.jpg", "https://photos.example.org/b.jpg"]
}
```

A API responde com `queued`. Consulte `GET /bulk-index/demo` para acompanhar o progresso ou `GET /bulk-index?limit=10` para listar os lotes recentes. Cada lote registra até 100 erros. Para uma nova tentativa, use outro `batch_id` ou omita o campo para gerar um ID.

## Limites de uso

- **Execução local.** Use um único processo. Reiniciar apaga o histórico dos lotes em memória. Os vetores persistem no banco.
- **Privacidade.** A API atende uma coleção compartilhada sem autenticação. Use imagens com consentimento e revise os candidatos manualmente. Antes de hospedar o serviço, implemente autorização por coleção e defina regras de retenção e exclusão dos dados biométricos.
- **Imagens.** A API aceita JPEG, PNG, WebP e HEIF de até 10 MiB e 24 megapixels. Limite o corpo da requisição também no proxy, antes do processamento multipart.

## Licença

O código deste projeto segue a [licença MIT](LICENSE). Os pesos pré-treinados do InsightFace têm [termos próprios para pesquisa não comercial](https://github.com/deepinsight/insightface/blob/master/python-package/docs/model_zoo.md).
