import os
from fastapi import APIRouter, HTTPException
from app.db.pg import get_conn, put_conn

router = APIRouter()


@router.get("/metrics/summary")
def metrics_summary(hours: int = 24):
    """
    Production monitoring summary (continuous):
    - p50/p95 latency by endpoint family
    - 5xx error rate
    - docs/day, runs/day
    - retrieval proxies: evidence coverage, top1 score
    - decision mix, risk mix
    - top failing clause_keys
    """
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # ---- Throughput ----
            cur.execute("SELECT COUNT(*) FROM documents WHERE created_at >= now() - (%s || ' hours')::interval", (hours,))
            docs = int(cur.fetchone()[0])

            cur.execute("SELECT COUNT(*) FROM runs WHERE created_at >= now() - (%s || ' hours')::interval", (hours,))
            runs = int(cur.fetchone()[0])

            # ---- API latency + error rate (from api_request_metrics) ----
            def latency_stats(path_like: str):
                cur.execute(
                    """
                    SELECT
                      COALESCE(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY latency_ms), 0),
                      COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0),
                      COUNT(*),
                      SUM(CASE WHEN status_code >= 500 THEN 1 ELSE 0 END)
                    FROM api_request_metrics
                    WHERE ts >= now() - (%s || ' hours')::interval
                      AND path LIKE %s
                    """,
                    (hours, path_like),
                )
                p50, p95, n, e = cur.fetchone()
                err_rate = (float(e) / float(n)) if n else 0.0
                return {"p50_ms": float(p50), "p95_ms": float(p95), "count": int(n), "error_rate": err_rate}

            api_lat = {
                "upload": latency_stats("/api/upload"),
                "process": latency_stats("/api/process/%"),
                "index": latency_stats("/api/index/%"),
                "run_pack": latency_stats("/api/run/%"),
                "pipeline": latency_stats("/api/pipeline/%"),
                "retrieve": latency_stats("/api/retrieve/%"),
            }

            # overall 5xx rate
            cur.execute(
                """
                SELECT COUNT(*), SUM(CASE WHEN status_code >= 500 THEN 1 ELSE 0 END)
                FROM api_request_metrics
                WHERE ts >= now() - (%s || ' hours')::interval
                """,
                (hours,),
            )
            total_req, total_5xx = cur.fetchone()
            total_req = int(total_req)
            total_5xx = int(total_5xx or 0)
            overall_5xx_rate = (total_5xx / total_req) if total_req else 0.0

            # ---- Run-level quality proxies (from run_metrics) ----
            cur.execute(
                """
                SELECT
                  COALESCE(AVG(evidence_coverage), 0),
                  COALESCE(AVG(ambiguity_rate), 0),
                  COALESCE(AVG(required_failed), 0),
                  COALESCE(AVG(high_not_present), 0),
                  COALESCE(AVG(avg_top1_score), 0),
                  COALESCE(AVG(avg_confidence), 0),
                  COUNT(*)
                FROM run_metrics
                WHERE ts >= now() - (%s || ' hours')::interval
                """,
                (hours,),
            )
            cov, amb, req_fail, high_fail, top1, avg_conf, runm_n = cur.fetchone()

            run_proxy = {
                "runs_with_metrics": int(runm_n),
                "avg_evidence_coverage": float(cov),
                "avg_ambiguity_rate": float(amb),
                "avg_required_failed": float(req_fail),
                "avg_high_not_present": float(high_fail),
                "avg_top1_score": float(top1),
                "avg_confidence": float(avg_conf),
            }

            # ---- Decision distribution (from clause_results) ----
            cur.execute(
                """
                SELECT cr.decision::text, COUNT(*)
                FROM clause_results cr
                JOIN runs r ON r.run_id = cr.run_id
                WHERE r.created_at >= now() - (%s || ' hours')::interval
                GROUP BY cr.decision::text
                ORDER BY COUNT(*) DESC
                """,
                (hours,),
            )
            decision_dist = [{"decision": d, "count": int(c)} for (d, c) in cur.fetchall()]

            # ---- Risk distribution ----
            cur.execute(
                """
                SELECT cr.risk::text, COUNT(*)
                FROM clause_results cr
                JOIN runs r ON r.run_id = cr.run_id
                WHERE r.created_at >= now() - (%s || ' hours')::interval
                GROUP BY cr.risk::text
                ORDER BY COUNT(*) DESC
                """,
                (hours,),
            )
            risk_dist = [{"risk": d, "count": int(c)} for (d, c) in cur.fetchall()]

            # ---- Top failing clause keys (required clauses not PRESENT) ----
            cur.execute(
                """
                SELECT c.clause_key, COUNT(*)
                FROM clause_results cr
                JOIN runs r ON r.run_id = cr.run_id
                JOIN clauses c ON c.clause_id = cr.clause_id
                WHERE r.created_at >= now() - (%s || ' hours')::interval
                  AND c.required = true
                  AND cr.decision::text <> 'PRESENT'
                GROUP BY c.clause_key
                ORDER BY COUNT(*) DESC
                LIMIT 10
                """,
                (hours,),
            )
            top_failing = [{"clause_key": k, "count": int(c)} for (k, c) in cur.fetchall()]

        return {
            "window_hours": hours,
            "throughput": {"docs": docs, "runs": runs},
            "api": {
                "overall_5xx_rate": overall_5xx_rate,
                "latency_by_endpoint": api_lat
            },
            "retrieval_proxies": run_proxy,
            "decision_distribution": decision_dist,
            "risk_distribution": risk_dist,
            "top_failing_required_clauses": top_failing,
        }

    finally:
        put_conn(conn)




@router.post("/metrics/clear")
def metrics_clear(mode: str, token: str):
    """
    mode:
      - last_run
      - last_24h
      - all
    """
    enabled = os.getenv("METRICS_CLEAR_ENABLED", "false").lower() == "true"
    if not enabled:
        raise HTTPException(status_code=403, detail="Metrics clear is disabled")

    expected = os.getenv("METRICS_CLEAR_TOKEN", "")
    if not expected or token != expected:
        raise HTTPException(status_code=401, detail="Invalid token")

    mode = (mode or "").strip().lower()
    if mode not in {"last_run", "last_24h", "all"}:
        raise HTTPException(status_code=400, detail="Invalid mode. Use last_run | last_24h | all")

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if mode == "all":
                cur.execute("TRUNCATE TABLE api_request_metrics RESTART IDENTITY")
                cur.execute("TRUNCATE TABLE run_metrics RESTART IDENTITY")
                conn.commit()
                return {"ok": True, "mode": "all"}

            if mode == "last_24h":
                cur.execute("DELETE FROM api_request_metrics WHERE ts >= now() - interval '24 hours'")
                cur.execute("DELETE FROM run_metrics WHERE ts >= now() - interval '24 hours'")
                conn.commit()
                return {"ok": True, "mode": "last_24h"}

            # mode == "last_run"
            cur.execute("SELECT run_id, ts FROM run_metrics ORDER BY ts DESC LIMIT 1")
            row = cur.fetchone()
            if not row:
                return {"ok": True, "mode": "last_run", "note": "No run_metrics rows found"}

            last_run_id, last_run_ts = row

            # Delete that run_metrics row
            cur.execute("DELETE FROM run_metrics WHERE run_id=%s::uuid", (str(last_run_id),))

            # Also delete request metrics in a small time window around that run
            # (approximation, since api_request_metrics doesn't store run_id)
            cur.execute(
                """
                DELETE FROM api_request_metrics
                WHERE ts BETWEEN (%s::timestamptz - interval '5 minutes')
                            AND (%s::timestamptz + interval '5 minutes')
                """,
                (last_run_ts, last_run_ts),
            )

        conn.commit()
        return {"ok": True, "mode": "last_run", "run_id": str(last_run_id), "ts": str(last_run_ts)}
    finally:
        put_conn(conn)

