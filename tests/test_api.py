import os
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from app import batches
from main import app

URL = "https://photos.example.org/group.png"
VECTOR = [1.0] * 512


class ApiTests(TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.enterContext(
            patch.dict(
                os.environ,
                IMAGE_ORIGIN="https://photos.example.org",
                MAX_COSINE_DISTANCE="0.37",
            )
        )
        self.enterContext(patch.object(batches, "_storage", {}))
        self.db = self.enterContext(patch("app.indexing.get_supabase")).return_value
        self.model = self.enterContext(
            patch("app.indexing.get_face_model")
        ).return_value
        self.model.get.return_value = [SimpleNamespace(embedding=np.array(VECTOR))]
        image = BytesIO()
        Image.new("RGB", (2, 1), (10, 20, 30)).save(image, "PNG")
        self.png = image.getvalue()

    def test_extract_converts_to_bgr(self):
        response = self.client.post("/extract-embedding", files={"image": self.png})
        self.assertEqual(response.json(), {"embedding": VECTOR, "dim": 512})
        self.assertEqual(self.model.get.call_args.args[0][0, 0].tolist(), [30, 20, 10])

    def test_invalid_media_and_missing_face(self):
        self.model.get.return_value = []
        for data, expected in [(b"invalid", 400), (self.png, 422)]:
            response = self.client.post("/extract-embedding", files={"image": data})
            self.assertEqual(response.status_code, expected)

    @patch("app.images.httpx.stream")
    def test_one_insert_per_photo(self, stream):
        stream.return_value.__enter__.return_value = httpx.Response(
            200, request=httpx.Request("GET", URL), stream=httpx.ByteStream(self.png)
        )
        self.model.get.return_value *= 2
        response = self.client.post("/index-image", json={"url": URL})
        self.assertEqual(response.json()["faces_indexed"], 2)
        self.db.table.assert_called_once_with("face_embeddings")
        self.db.table.return_value.insert.assert_called_once_with(
            [{"image_url": URL, "embedding": VECTOR}] * 2
        )

    @patch("app.images.httpx.stream")
    def test_reject_untrusted_urls_before_fetching(self, stream):
        for url in [
            "http://localhost/a",
            URL + "?token=secret",
            "https://photos.example.org.evil.test/a",
        ]:
            self.assertEqual(
                self.client.post("/index-image", json={"url": url}).status_code, 422
            )
            self.assertEqual(
                self.client.post("/bulk-index", json={"urls": [URL, url]}).status_code,
                422,
            )
        stream.assert_not_called()

    def test_search(self):
        self.db.rpc.return_value.execute.return_value.data = []
        response = self.client.post("/search", json={"embedding": VECTOR, "limit": 2})
        self.assertEqual(response.json(), {"threshold": 0.37, "results": []})
        self.db.rpc.assert_called_once_with(
            "match_faces",
            {"query_embedding": VECTOR, "match_threshold": 0.37, "match_count": 2},
        )

    def test_requires_calibrated_threshold(self):
        for value in ["", "invalid", "0", "2", "nan"]:
            os.environ["MAX_COSINE_DISTANCE"] = value
            response = self.client.post("/search", json={"embedding": VECTOR})
            self.assertEqual(response.status_code, 503)
        self.db.rpc.assert_not_called()

    def test_invalid_query(self):
        for vector in [VECTOR[:-1], VECTOR + [1], [0] * 512]:
            self.assertEqual(
                self.client.post("/search", json={"embedding": vector}).status_code, 422
            )
        self.db.rpc.assert_not_called()

    @patch("app.batches.index_photo")
    def test_partial_failure_and_duplicate_id(self, index):
        def process(url):
            if url != URL:
                raise RuntimeError("private detail")

        index.side_effect = process
        payload = {"urls": [URL, URL + "2"], "batch_id": "demo"}
        self.assertEqual(
            self.client.post("/bulk-index", json=payload).json()["status"], "queued"
        )
        status = self.client.get("/bulk-index/demo").json()
        self.assertEqual(status["status"], "completed")
        self.assertEqual(
            (status["successful"], status["failed"], status["progress_percent"]),
            (1, 1, 100),
        )
        self.assertNotIn("private detail", str(status))
        self.assertEqual(self.client.post("/bulk-index", json=payload).status_code, 400)
        self.assertEqual(self.client.get("/bulk-index").json()["batches"], [status])
        self.assertEqual(self.client.get("/bulk-index/unknown").status_code, 404)
