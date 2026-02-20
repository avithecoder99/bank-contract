import re
from typing import Any

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()

def score_checklist(evidence_text: str, clause_config: dict[str, Any]) -> dict:
    """
    Evidence-based checklist scoring using:
      - bm25_keywords
      - synonyms
      - must_have_elements (best-effort token matching)
    Returns score + per-item hits for explainability.
    """
    text = _norm(evidence_text)

    keywords = clause_config.get("bm25_keywords", []) or []
    synonyms = clause_config.get("synonyms", []) or []
    musts = clause_config.get("must_have_elements", []) or []

    # Build pattern list (keywords + synonyms)
    patterns = []
    for k in keywords + synonyms:
        k = _norm(k)
        if k:
            patterns.append(k)

    kw_hits = []
    if patterns:
        for p in patterns:
            kw_hits.append({"term": p, "hit": (p in text)})
        kw_score = sum(1 for x in kw_hits if x["hit"]) / max(1, len(kw_hits))
    else:
        kw_score = 0.0

    # Must-have elements are descriptive; we do a simple heuristic:
    # split into meaningful tokens and check any token appears.
    must_hits = []
    for m in musts:
        m_norm = _norm(m)
        tokens = [t for t in re.split(r"[^a-z0-9]+", m_norm) if len(t) >= 4]
        hit = any(t in text for t in tokens) if tokens else False
        must_hits.append({"element": m, "hit": hit, "tokens": tokens[:8]})

    must_score = sum(1 for x in must_hits if x["hit"]) / max(1, len(must_hits)) if must_hits else 0.0

    # Weighted score (keywords do better for precision; must-have for coverage)
    score = 0.6 * kw_score + 0.4 * must_score

    return {
        "score": float(score),
        "kw_score": float(kw_score),
        "must_score": float(must_score),
        "kw_hits": kw_hits,
        "must_hits": must_hits,
    }
