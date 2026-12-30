"""Decode local and remote photos using the same resource limits."""

import os
from io import BytesIO
from typing import BinaryIO

import httpx
import numpy as np
from fastapi import HTTPException
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 24_000_000


def decode(source: BinaryIO) -> np.ndarray:
    try:
        with Image.open(source, formats=["JPEG", "PNG", "HEIF", "WEBP"]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, "Imagem excede o limite de pixels")
            rgb = ImageOps.exif_transpose(image).convert("RGB")
            return np.asarray(rgb)[:, :, ::-1].copy()
    except Image.DecompressionBombError:
        raise HTTPException(413, "Imagem excede o limite de pixels") from None
    except (OSError, ValueError, SyntaxError):
        raise HTTPException(400, "Imagem inválida ou formato incompatível") from None


def validate_url(value: str) -> str:
    origin = os.getenv("IMAGE_ORIGIN", "").rstrip("/")
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL:
        raise ValueError("URL inválida") from None
    if (
        not origin.startswith("https://")
        or not value.startswith(origin + "/")
        or str(url.copy_with(path="/", query=None, fragment=None)) != origin + "/"
        or url.userinfo
        or url.query
        or url.fragment
    ):
        raise ValueError("Use uma URL HTTPS permanente da origem configurada")
    return value


def download(url: str) -> np.ndarray:
    data = BytesIO()
    try:
        with httpx.stream(
            "GET",
            url,
            timeout=30,
            follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
        ) as response:
            response.raise_for_status()
            for chunk in response.iter_raw():
                if data.tell() + len(chunk) > MAX_BYTES:
                    raise HTTPException(413, "Imagem excede 10 MiB")
                data.write(chunk)
    except httpx.HTTPError:
        raise HTTPException(502, "Erro ao baixar imagem") from None
    data.seek(0)
    return decode(data)
