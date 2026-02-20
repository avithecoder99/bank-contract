import os
import json
import tempfile
from typing import List, Tuple

import numpy as np
import faiss
import torch
from transformers import AutoTokenizer, AutoModel

from app.storage.s3 import get_s3, ensure_bucket
from app.storage.object_store import parse_s3_uri


class Embedder:
    def __init__(self, model_name: str):
        self.model_name = model_name
        self.tokenizer = AutoTokenizer.from_pretrained(model_name)
        self.model = AutoModel.from_pretrained(model_name)
        self.model.eval()

    @torch.no_grad()
    def embed_texts(self, texts: List[str], batch_size: int = 16) -> np.ndarray:
        vecs = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i+batch_size]
            enc = self.tokenizer(batch, padding=True, truncation=True, return_tensors="pt", max_length=512)
            out = self.model(**enc)
            # mean pooling
            last = out.last_hidden_state  # [B, T, H]
            mask = enc["attention_mask"].unsqueeze(-1)  # [B, T, 1]
            summed = (last * mask).sum(dim=1)
            counts = mask.sum(dim=1).clamp(min=1)
            mean = summed / counts
            vecs.append(mean.cpu().numpy().astype("float32"))
        return np.vstack(vecs)


def l2_normalize(x: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return x / norms


def build_faiss_cosine(vectors: np.ndarray) -> faiss.Index:
    # cosine similarity = inner product on normalized vectors
    dim = vectors.shape[1]
    index = faiss.IndexFlatIP(dim)
    index.add(vectors)
    return index


def upload_bytes_to_s3(storage_uri: str, data: bytes, content_type: str = "application/octet-stream"):
    s3 = get_s3()
    bucket, key = parse_s3_uri(storage_uri)
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=content_type)


def build_and_store_faiss(doc_id: str, chunk_ids: List[str], texts: List[str], extracted_prefix_uri: str) -> Tuple[str, str]:
    """
    Stores:
      - FAISS index: s3://.../derived/<sha>/indexes/<doc_id>/faiss.index
      - id map:     s3://.../derived/<sha>/indexes/<doc_id>/id_map.json
    """
    model_name = os.getenv("EMBEDDING_MODEL", "intfloat/e5-base-v2")
    batch_size = int(os.getenv("EMBEDDING_BATCH_SIZE", "16"))

    embedder = Embedder(model_name)
    vecs = embedder.embed_texts(texts, batch_size=batch_size)
    vecs = l2_normalize(vecs)

    index = build_faiss_cosine(vecs)

    # write to temp, then upload
    with tempfile.TemporaryDirectory() as td:
        idx_path = os.path.join(td, "faiss.index")
        faiss.write_index(index, idx_path)
        with open(idx_path, "rb") as f:
            idx_bytes = f.read()

        id_map = {"doc_id": doc_id, "embedding_model": model_name, "chunk_ids": chunk_ids}
        id_map_bytes = json.dumps(id_map, indent=2).encode("utf-8")

    # Build URIs under derived prefix
    # extracted_prefix_uri is like s3://contracts/derived/<sha256>
    faiss_uri = f"{extracted_prefix_uri.rstrip('/')}/indexes/{doc_id}/faiss.index"
    map_uri   = f"{extracted_prefix_uri.rstrip('/')}/indexes/{doc_id}/id_map.json"

    upload_bytes_to_s3(faiss_uri, idx_bytes)
    upload_bytes_to_s3(map_uri, id_map_bytes, content_type="application/json")

    return faiss_uri, map_uri
