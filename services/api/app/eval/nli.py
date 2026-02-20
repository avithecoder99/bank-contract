# services/api/app/eval/nli.py
import os
import torch
import torch.nn.functional as F
from transformers import AutoTokenizer, AutoModelForSequenceClassification

_tok = None
_model = None

def _is_true(v: str) -> bool:
    return (v or "").lower() in ("1", "true", "yes", "y")

def _load():
    """
    Offline-first loader.
    - If NLI_MODEL points to a local folder, it loads from there.
    - If NLI_LOCAL_ONLY=true (default), it will NOT try to download anything.
    - If model is missing, we raise and caller will fallback safely.
    """
    global _tok, _model
    if _tok is not None and _model is not None:
        return _tok, _model

    name = os.getenv("NLI_MODEL", "microsoft/deberta-v3-base-mnli")
    local_only = _is_true(os.getenv("NLI_LOCAL_ONLY", "true"))

    # IMPORTANT: local_files_only=True prevents any network calls
    _tok = AutoTokenizer.from_pretrained(name, local_files_only=local_only)
    _model = AutoModelForSequenceClassification.from_pretrained(name, local_files_only=local_only)
    _model.eval()
    return _tok, _model

@torch.no_grad()
def nli_entailment_prob(premise: str, hypothesis: str) -> dict:
    """
    Returns entail/neutral/contradiction probabilities.
    If model isn't available locally, returns a safe fallback instead of crashing.
    """
    try:
        tok, model = _load()
    except Exception as e:
        # ✅ Safe fallback: do not crash run_pack, just signal "unknown"
        return {
            "entailment": 0.0,
            "neutral": 1.0,
            "contradiction": 0.0,
            "raw": {"fallback": True, "error": str(e)}
        }

    enc = tok(premise, hypothesis, truncation=True, padding=True, return_tensors="pt", max_length=512)
    logits = model(**enc).logits.squeeze(0)
    probs = F.softmax(logits, dim=-1).cpu().tolist()

    id2label = {i: (lab or "").lower() for i, lab in model.config.id2label.items()}
    raw = {id2label[i]: float(probs[i]) for i in range(len(probs))}

    return {
        "entailment": raw.get("entailment", 0.0),
        "neutral": raw.get("neutral", 0.0),
        "contradiction": raw.get("contradiction", 0.0),
        "raw": raw
    }
