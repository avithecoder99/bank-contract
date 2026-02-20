from fastapi import APIRouter, HTTPException
from app.db.pg import get_conn, put_conn

router = APIRouter()

@router.get("/runs/{run_id}")
def get_run(run_id: str):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT run_id::text, doc_id::text, status, created_at, completed_at FROM runs WHERE run_id=%s::uuid", (run_id,))
            run = cur.fetchone()
            if not run:
                raise HTTPException(status_code=404, detail="run_id not found")

            cur.execute(
                """
                SELECT c.clause_key, c.clause_name, c.severity::text, c.required,
                       cr.decision::text, cr.confidence, cr.risk::text, cr.risk_reasons
                FROM clause_results cr
                JOIN clauses c ON cr.clause_id = c.clause_id
                WHERE cr.run_id=%s::uuid
                ORDER BY c.clause_key
                """,
                (run_id,),
            )
            results = cur.fetchall()

            # Evidence per clause
            evidence_map = {}
            cur.execute(
                """
                SELECT c.clause_key, e.chunk_id::text, e.page_num, e.section_path, e.span_text, e.score
                FROM evidence_spans e
                JOIN clause_results cr ON e.result_id = cr.result_id
                JOIN clauses c ON cr.clause_id = c.clause_id
                WHERE cr.run_id=%s::uuid
                ORDER BY c.clause_key, e.score DESC
                """,
                (run_id,),
            )
            for ck, chunk_id, page_num, section_path, span_text, score in cur.fetchall():
                evidence_map.setdefault(ck, []).append({
                    "chunk_id": chunk_id,
                    "page_num": page_num,
                    "section_path": section_path,
                    "text": span_text,
                    "score": score,
                })

        return {
            "run": {
                "run_id": run[0],
                "doc_id": run[1],
                "status": run[2],
                "created_at": run[3].isoformat() if run[3] else None,
                "completed_at": run[4].isoformat() if run[4] else None,
            },
            "results": [
                {
                    "clause_key": r[0],
                    "clause_name": r[1],
                    "severity": r[2],
                    "required": bool(r[3]),
                    "decision": r[4],
                    "confidence": float(r[5]),
                    "risk": r[6],
                    "risk_reasons": r[7],
                    "evidence": evidence_map.get(r[0], []),
                }
                for r in results
            ]
        }
    finally:
        put_conn(conn)
