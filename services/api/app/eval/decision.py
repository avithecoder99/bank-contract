import os

def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))

def decide_combined(check_score: float, entail_prob: float) -> tuple[str, float, dict]:
    """
    Decision using BOTH:
      - checklist score (0..1)
      - NLI entailment prob (0..1)
    """
    c_present = float(os.getenv("CHECKLIST_PRESENT", "0.60"))
    c_partial = float(os.getenv("CHECKLIST_PARTIAL", "0.35"))

    n_present = float(os.getenv("NLI_ENTAIL_PRESENT", "0.65"))
    n_partial = float(os.getenv("NLI_ENTAIL_PARTIAL", "0.45"))

    # Simple strong signals
    if check_score >= c_present or entail_prob >= n_present:
        decision = "PRESENT"
    elif check_score >= c_partial or entail_prob >= n_partial:
        decision = "PARTIAL"
    elif max(check_score, entail_prob) >= 0.20:
        decision = "AMBIGUOUS"
    else:
        decision = "ABSENT"

    # Confidence: combine both signals
    conf = _clamp01(0.55 * entail_prob + 0.45 * check_score)

    details = {
        "check_score": float(check_score),
        "entail_prob": float(entail_prob),
        "thresholds": {
            "check_present": c_present, "check_partial": c_partial,
            "nli_present": n_present, "nli_partial": n_partial
        }
    }
    return decision, conf, details

def risk_from_clause(decision: str, severity: str) -> tuple[str, list[dict]]:
    severity = (severity or "MEDIUM").upper()

    if decision == "PRESENT":
        return "LOW", [{"rule": "CLAUSE_PRESENT", "msg": "Clause appears present per evidence."}]

    if decision in ("PARTIAL", "AMBIGUOUS"):
        if severity == "HIGH":
            return "HIGH", [{"rule": "CLAUSE_WEAK_OR_UNCLEAR", "msg": "Clause is weak/unclear for a high-severity requirement."}]
        return "MEDIUM", [{"rule": "CLAUSE_WEAK_OR_UNCLEAR", "msg": "Clause is weak/unclear; needs review."}]

    if severity == "HIGH":
        return "HIGH", [{"rule": "CLAUSE_MISSING", "msg": "High-severity clause missing."}]
    return "MEDIUM", [{"rule": "CLAUSE_MISSING", "msg": "Clause missing."}]
