# services/api/app/routes/run_pack.py

import os
import requests
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from psycopg2.extras import Json

from app.db.pg import get_conn, put_conn
from app.routes.retrieve import retrieve as retrieve_internal, RetrieveRequest
from app.eval.checklist import score_checklist
from app.eval.nli import nli_entailment_prob
from app.eval.decision import decide_combined, risk_from_clause
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


class RunRequest(BaseModel):
    # Reserved for future overrides (e.g., custom clause pack params)
    pass


def _maybe_narrate(decision: str, clause_key: str, clause_name: str, hypothesis: str, evidence: list[dict]) -> str | None:
    """
    Optional Mistral narrator (fully offline if you host it internally behind an endpoint).
    This MUST NOT affect the decision. It's only a human-readable summary.
    """
    enabled = os.getenv("NARRATOR_ENABLED", "false").lower() == "true"
    if not enabled:
        return None

    endpoint = os.getenv("NARRATOR_ENDPOINT", "").strip()
    model = os.getenv("NARRATOR_MODEL", "mistral-7b-instruct").strip()
    if not endpoint:
        return None

    evidence_lines = []
    for i, ev in enumerate(evidence[:3], start=1):
        evidence_lines.append(f"{i}) (p{ev.get('page_start')}) {ev.get('sentence')}")

    prompt = (
        "You are a banking contract review assistant. "
        "Write a short, factual explanation (3-5 sentences) using ONLY the provided evidence. "
        "Do not invent text not in evidence.\n\n"
        f"Clause: {clause_key} - {clause_name}\n"
        f"Requirement: {hypothesis}\n"
        f"Decision: {decision}\n"
        "Evidence:\n" + ("\n".join(evidence_lines) if evidence_lines else "(no evidence)") + "\n\n"
        "Output: a concise explanation and what is missing (if any)."
    )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You must only use evidence provided."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": 220,
    }

    try:
        r = requests.post(endpoint, json=payload, timeout=30)
        r.raise_for_status()
        data = r.json()
        # OpenAI-style response schema (common for vLLM/TGI compatibility)
        return (data.get("choices", [{}])[0].get("message", {}) or {}).get("content")
    except Exception as e:
        log.info("narrator_failed", clause_key=clause_key, error=str(e))
        return None


@router.post("/run/{doc_id}/{pack_name}/{pack_version}")
def run_clause_pack(doc_id: str, pack_name: str, pack_version: str, req: RunRequest | None = None):
    conn = get_conn()
    try:
        # Look up pack + clauses
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pack_id FROM clause_packs WHERE pack_name=%s AND pack_version=%s",
                (pack_name, pack_version),
            )
            pack_row = cur.fetchone()
            if not pack_row:
                raise HTTPException(status_code=404, detail="Clause pack not found")
            pack_id = pack_row[0]

            cur.execute(
                """
                SELECT clause_id::text, clause_key, clause_name, hypothesis, severity::text, required, config
                FROM clauses
                WHERE pack_id=%s
                ORDER BY clause_key
                """,
                (pack_id,),
            )
            clauses = cur.fetchall()

        if not clauses:
            raise HTTPException(status_code=400, detail="No clauses in this pack")

        # Create run
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO runs (doc_id, pack_id, status, started_at, params)
                VALUES (%s, %s, 'RUNNING', now(), %s::jsonb)
                RETURNING run_id::text
                """,
                (
                    doc_id,
                    pack_id,
                    Json(
                        {
                            "engine": "hybrid_rrf_rerank",
                            "top_sentences": int(os.getenv("TOP_SENTENCES", "3")),
                            "signals": ["checklist", "nli"],
                            "nli_model": os.getenv("NLI_MODEL", "microsoft/deberta-v3-base-mnli"),
                        }
                    ),
                ),
            )
            run_id = cur.fetchone()[0]
        conn.commit()

        results_out: list[dict] = []

        # Evaluate each clause
        for clause_id, clause_key, clause_name, hypothesis, severity, required, config in clauses:
            # Use hypothesis as the query (best for clause presence)
            retr = retrieve_internal(doc_id, RetrieveRequest(query=hypothesis))
            evidence = retr.get("evidence_sentences", [])

            # Premise: join top evidence sentences (evidence-first)
            premise = " ".join([e["sentence"] for e in evidence[:3]]) if evidence else ""

            # 1) Checklist scoring (explainable)
            check = score_checklist(premise, config or {})

            # 2) NLI entailment scoring (semantic presence)
            nli = nli_entailment_prob(
                premise if premise else "No supporting text found.",
                hypothesis
            )

            # 3) Combined decision
            decision, conf, details = decide_combined(check["score"], nli["entailment"])
            risk, base_reasons = risk_from_clause(decision, severity)

            # Add explainability payload into risk_reasons (auditable)
            reasons = base_reasons + [{
                "rule": "EVAL_SIGNALS",
                "msg": "Decision derived from checklist + NLI on retrieved evidence.",
                "signals": {
                    "checklist": check,
                    "nli": nli,
                    "decision_details": details
                }
            }]

            # Optional narrator summary (does not affect decision)
            narrative = _maybe_narrate(decision, clause_key, clause_name, hypothesis, evidence)

            extracted_fields = {}
            if narrative:
                extracted_fields["narrative"] = narrative

            # Store result + evidence spans
            conn2 = get_conn()
            try:
                with conn2.cursor() as cur2:
                    cur2.execute(
                        """
                        INSERT INTO clause_results (run_id, clause_id, decision, confidence, risk, risk_reasons, extracted_fields)
                        VALUES (%s::uuid, %s::uuid, %s::clause_decision, %s, %s::risk_level, %s::jsonb, %s::jsonb)
                        ON CONFLICT (run_id, clause_id)
                        DO UPDATE SET decision=EXCLUDED.decision,
                                     confidence=EXCLUDED.confidence,
                                     risk=EXCLUDED.risk,
                                     risk_reasons=EXCLUDED.risk_reasons,
                                     extracted_fields=EXCLUDED.extracted_fields,
                                     created_at=now()
                        RETURNING result_id::text
                        """,
                        (run_id, clause_id, decision, float(conf), risk, Json(reasons), Json(extracted_fields)),
                    )
                    result_id = cur2.fetchone()[0]

                    # Replace evidence spans for idempotency
                    cur2.execute("DELETE FROM evidence_spans WHERE result_id=%s::uuid", (result_id,))

                    for ev in evidence:
                        cur2.execute(
                            """
                            INSERT INTO evidence_spans (result_id, chunk_id, page_num, section_path, span_text, char_start, char_end, score)
                            VALUES (%s::uuid, %s::uuid, %s, %s, %s, NULL, NULL, %s)
                            """,
                            (
                                result_id,
                                ev["chunk_id"],
                                ev.get("page_start"),
                                ev.get("section_path"),
                                ev["sentence"],
                                float(ev.get("score", 0.0)),
                            ),
                        )

                    # Audit event
                    cur2.execute(
                        """
                        INSERT INTO audit_events (event_type, actor, doc_id, run_id, payload)
                        VALUES (%s, %s, %s::uuid, %s::uuid, %s::jsonb)
                        """,
                        (
                            "CLAUSE_EVAL",
                            "api",
                            doc_id,
                            run_id,
                            Json(
                                {
                                    "clause_key": clause_key,
                                    "decision": decision,
                                    "risk": risk,
                                    "confidence": float(conf),
                                    "signals": {"check_score": check["score"], "nli_entail": nli["entailment"]},
                                }
                            ),
                        ),
                    )

                conn2.commit()
            finally:
                put_conn(conn2)

            results_out.append(
                {
                    "clause_key": clause_key,
                    "clause_name": clause_name,
                    "severity": severity,
                    "required": bool(required),
                    "decision": decision,
                    "confidence": float(conf),
                    "risk": risk,
                    "top_evidence": evidence,
                    "signals": {
                        "check_score": check["score"],
                        "nli_entailment": nli["entailment"],
                    },
                    "narrative": narrative,
                }
            )

        # Mark run completed
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE runs SET status='COMPLETED', completed_at=now() WHERE run_id=%s::uuid",
                (run_id,),
            )
        conn.commit()

        # -------------------------
        # ✅ NEW: run_metrics write
        # -------------------------
        total = len(results_out)
        if total > 0:
            decisions = {}
            risks = {}
            required_failed = 0
            high_not_present = 0
            ambiguous = 0
            evidence_found = 0
            top1_scores = []
            confs = []

            for r in results_out:
                d = r.get("decision")
                decisions[d] = decisions.get(d, 0) + 1

                rk = r.get("risk")
                risks[rk] = risks.get(rk, 0) + 1

                if r.get("required") and d != "PRESENT":
                    required_failed += 1

                if (r.get("severity") == "HIGH") and d != "PRESENT":
                    high_not_present += 1

                if d == "AMBIGUOUS":
                    ambiguous += 1

                ev = r.get("top_evidence") or []
                if ev:
                    evidence_found += 1
                    s = ev[0].get("score")
                    if s is not None:
                        try:
                            top1_scores.append(float(s))
                        except Exception:
                            pass

                c = r.get("confidence")
                if c is not None:
                    try:
                        confs.append(float(c))
                    except Exception:
                        pass

            ambiguity_rate = float(ambiguous) / float(total)
            evidence_coverage = float(evidence_found) / float(total)
            avg_top1 = (sum(top1_scores) / len(top1_scores)) if top1_scores else None
            avg_conf = (sum(confs) / len(confs)) if confs else 0.0

            connm = get_conn()
            try:
                with connm.cursor() as curm:
                    curm.execute(
                        """
                        INSERT INTO run_metrics
                          (run_id, doc_id, pack_name, pack_version, total_clauses, required_failed,
                           high_not_present, ambiguity_rate, evidence_coverage, avg_top1_score,
                           avg_confidence, decisions, risks)
                        VALUES
                          (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                        ON CONFLICT (run_id)
                        DO UPDATE SET
                          ts=now(),
                          total_clauses=EXCLUDED.total_clauses,
                          required_failed=EXCLUDED.required_failed,
                          high_not_present=EXCLUDED.high_not_present,
                          ambiguity_rate=EXCLUDED.ambiguity_rate,
                          evidence_coverage=EXCLUDED.evidence_coverage,
                          avg_top1_score=EXCLUDED.avg_top1_score,
                          avg_confidence=EXCLUDED.avg_confidence,
                          decisions=EXCLUDED.decisions,
                          risks=EXCLUDED.risks
                        """,
                        (
                            run_id,
                            doc_id,
                            pack_name,
                            pack_version,
                            total,
                            required_failed,
                            high_not_present,
                            ambiguity_rate,
                            evidence_coverage,
                            avg_top1,
                            avg_conf,
                            Json(decisions),
                            Json(risks),
                        ),
                    )
                connm.commit()
            finally:
                put_conn(connm)

        log.info(
            "pack_run_completed",
            doc_id=doc_id,
            run_id=run_id,
            pack=f"{pack_name}:{pack_version}",
            clauses=len(results_out),
        )

        return {
            "run_id": run_id,
            "doc_id": doc_id,
            "pack": {"name": pack_name, "version": pack_version},
            "results": results_out,
        }

    finally:
        put_conn(conn)
