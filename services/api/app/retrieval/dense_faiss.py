import os
import json
import numpy as np
import faiss
import torch
from transformers import AutoTokenizer, AutoModel

from app.storage.object_store import download_bytes


_tokenizer = None
_model = None


def _get_embedder():
    global _tokenizer, _model
    model_name = os.getenv("EMBEDDING_MODEL", "intfloat/e5-base-v2")
    if _tokenizer is None or _model is None:
        _tokenizer = AutoTokenizer.from_pretrained(model_name)
        _model = AutoModel.from_pretrained(model_name)
        _model.eval()
    return _tokenizer, _model, model_name


@torch.no_grad()
def embed_query(text: str) -> np.ndarray:
    tok, model, _ = _get_embedder()
    enc = tok([text], padding=True, truncation=True, return_tensors="pt", max_length=512)
    out = model(**enc)
    last = out.last_hidden_state
    mask = enc["attention_mask"].unsqueeze(-1)
    summed = (last * mask).sum(dim=1)
    counts = mask.sum(dim=1).clamp(min=1)
    mean = (summed / counts).cpu().numpy().astype("float32")
    # L2 normalize for cosine/IP
    norm = np.linalg.norm(mean, axis=1, keepdims=True)
    norm[norm == 0] = 1.0
    return mean / norm


def load_faiss_and_map(faiss_uri: str, id_map_uri: str):
    idx_bytes = download_bytes(faiss_uri)
    id_map_bytes = download_bytes(id_map_uri)
    id_map = json.loads(id_map_bytes.decode("utf-8"))

    # Deserialize FAISS index from bytes
    arr = np.frombuffer(idx_bytes, dtype=np.uint8)
    index = faiss.deserialize_index(arr)

    chunk_ids = id_map["chunk_ids"]
    return index, chunk_ids


def dense_search(faiss_uri: str, id_map_uri: str, query: str, top_k: int = 20):
    index, chunk_ids = load_faiss_and_map(faiss_uri, id_map_uri)
    q = embed_query(query)
    scores, idxs = index.search(q, top_k)

    results = []
    for score, idx in zip(scores[0].tolist(), idxs[0].tolist()):
        if idx < 0:
            continue
        results.append({"chunk_id": chunk_ids[idx], "score": float(score), "source": "dense"})
    return results
