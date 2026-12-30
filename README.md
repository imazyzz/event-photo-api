![Event Photo API](docs/images/event-photo-api.jpg)

# Event Photo API

<p align="center">
  <a href="https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/imazyzz/event-photo-api/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3767A8?style=flat-square&amp;logo=python&amp;logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-006F65?style=flat-square&amp;logo=fastapi&amp;logoColor=white">
  <img alt="PostgreSQL with pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-336791?style=flat-square&amp;logo=postgresql&amp;logoColor=white">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-875A32?style=flat-square"></a>
</p>

**Which event photos am I in?** Give Event Photo API a reference photo to find likely matches in an album. If a group shot contains five detected faces, any of the five can lead you back to that photo. The API ranks candidates by similarity for a person to review.

[See the demo](#when-one-image-in-a-batch-fails) · [Run locally](#run-locally) · [Index and search photos](#index-and-search-photos) · [Explore the tests](tests/test_api.py)

## When one image in a batch fails

A client submits two files. The API indexes a valid PNG and reports an error for the second file. The client can then fix and resubmit just the failed image.

![GET /bulk-index/demo returns 100% progress with one successful image and one invalid file](docs/images/demo.png)

*Selected fields from a local API test with simulated downloads, face model, and database. The error message is translated into English. The cover is AI-generated.*

A batch reaches `completed` when the API has processed every URL. Check `failed` and `errors` before retrying. Resubmitting the entire batch would create duplicate records for photos that already succeeded.

## How search works

```mermaid
flowchart LR
    A["Event photos"] --> B["InsightFace · CPU<br/>All detected faces"]
    B --> C[("Supabase · pgvector<br/>One vector per face")]
    D["Reference photo"] --> E["InsightFace · CPU<br/>First detected face"]
    E --> F["Cosine distance search"]
    C --> F
    F --> G["Candidate photos"]
```

**Indexing.** The API checks the image origin, applies EXIF orientation, and converts the pixels to BGR. InsightFace generates a 512-dimensional vector for each detected face. A single insert saves all the vectors for that photo alongside its source URL in PostgreSQL.

**Search.** The client submits the reference vector. The SQL function `match_faces` compares it with the stored vectors, applies the distance threshold, and ranks the matches. A lower cosine distance indicates a closer match. The same photo can appear more than once because the query ranks individual faces.

| Design decision | Implementation |
| --- | --- |
| Check the origin before downloading and cap both file size and pixel count | [app/images.py](app/images.py) |
| Share the model and indexing logic across single images and batches | [app/indexing.py](app/indexing.py) |
| Process up to five photos concurrently and update progress as each finishes | [app/batches.py](app/batches.py) |
| Validate inputs and require a calibrated distance threshold | [main.py](main.py) |
| Run an exact vector search and break ties by ID | [supabase_setup.sql](supabase_setup.sql) |

## Run locally

Install Python 3.12 and a C++ compiler to build InsightFace. From the project root, run the following commands in Bash.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
uvicorn main:app --host 127.0.0.1 --port 8000
```

The [test suite](tests/test_api.py) generates images in memory and simulates network requests, model inference, and database calls. You can test multi-face inserts, URL restrictions, and partial batch failures without credentials.

Open the [interactive API docs](http://127.0.0.1:8000/docs) or check the health endpoint from another terminal.

```sh
curl http://127.0.0.1:8000/health
# {"status":"healthy"}
```

## Index and search photos

### 1. Set up a collection

Create a test project in Supabase and run [supabase_setup.sql](supabase_setup.sql) in the SQL Editor. The script creates a table with `bigint` IDs, enables row-level security, and restricts search access to the server role. Copy [.env.example](.env.example) to `.env` and fill in these values.

| Variable | Value |
| --- | --- |
| `SUPABASE_URL` | Your Supabase project URL. |
| `SUPABASE_KEY` | Server key with the `service_role` role. Keep it on the backend. |
| `IMAGE_ORIGIN` | The HTTPS origin of a photo server you control, without a path. The API stores and returns image URLs. Use permanent links without query parameters, credentials, or redirects. |
| `MAX_COSINE_DISTANCE` | Maximum accepted cosine distance, strictly between 0 and 2. Calibrate it with labeled pairs of faces from the same person and from different people. Measure false matches and missed matches before choosing a cutoff. |

Restart the API after editing `.env`. To run it with Docker, use the following commands.

```sh
docker build -t event-photo-api .
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env event-photo-api
```

### 2. Index a group photo and search for a face

InsightFace downloads the `buffalo_l` weights on first use. The example requires Bash, curl, and jq. Replace the sample URL with an authorized photo from your configured origin. Save a single-face reference photo as `reference.jpg` because the extraction endpoint uses the first face it detects.

```bash
set -eo pipefail
api=http://127.0.0.1:8000
curl -fsS "$api/index-image" -H 'Content-Type: application/json' \
  -d '{"url":"https://photos.example.org/group.jpg"}'

curl -fsS "$api/extract-embedding" -F image=@reference.jpg \
  | jq '{embedding, limit: 5}' \
  | curl -fsS "$api/search" -H 'Content-Type: application/json' --data-binary @-
```

The indexing response reports the number of faces stored in `faces_indexed`. The search response includes the applied `threshold` and up to five candidates in `results`. Each candidate contains an `id`, an `image_url`, and a `distance`.

### 3. Track a batch

Send up to 500 URLs in one `POST /bulk-index` request. Replace the example URLs with photos from your configured origin.

```json
{
  "batch_id": "demo",
  "urls": ["https://photos.example.org/a.jpg", "https://photos.example.org/b.jpg"]
}
```

The API returns `queued`. Use `GET /bulk-index/demo` to check progress or `GET /bulk-index?limit=10` to list recent batches. Each batch records up to 100 errors. To retry, choose a new `batch_id` or omit it to generate one automatically.

## Usage limits

- **Local execution.** Run a single API worker. Restarting clears the in-memory batch history. PostgreSQL retains the face vectors.
- **Privacy.** The API serves one shared collection without authentication. Obtain consent for the photos you use and review matches manually. Before hosting the service, add per-collection authorization and define retention and deletion rules for biometric data.
- **Images.** The API accepts JPEG, PNG, WebP, and HEIF images up to 10 MiB and 24 megapixels. Also limit request size at the proxy before multipart parsing.

## License

The source code is available under the [MIT License](LICENSE). The pretrained InsightFace weights have [separate terms for non-commercial research](https://github.com/deepinsight/insightface/blob/master/python-package/docs/model_zoo.md).
