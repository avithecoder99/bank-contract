import os
import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification

_tok = None
_model = None


def get_reranker():
    global _tok, _model
    model_name = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-base")
    if _tok is None or _model is None:
        _tok = AutoTokenizer.from_pretrained(model_name)
        _model = AutoModelForSequenceClassification.from_pretrained(model_name)
        _model.eval()
    return _tok, _model, model_name


@torch.no_grad()
def rerank(query: str, candidates: list[dict], batch_size: int = 16) -> list[dict]:
    """
    candidates: [{"chunk_id":..., "text":..., ...}, ...]
    Returns same list with reranker_score and sorted desc.
    """
    tok, model, _ = get_reranker()
    out = []

    for i in range(0, len(candidates), batch_size):
        batch = candidates[i:i+batch_size]
        pairs = [(query, c["text"]) for c in batch]
        enc = tok(pairs, padding=True, truncation=True, return_tensors="pt", max_length=512)
        logits = model(**enc).logits.squeeze(-1)
        scores = logits.detach().cpu().tolist()

        for c, s in zip(batch, scores):
            c2 = dict(c)
            c2["reranker_score"] = float(s)
            out.append(c2)

    out.sort(key=lambda x: x["reranker_score"], reverse=True)
    return out
