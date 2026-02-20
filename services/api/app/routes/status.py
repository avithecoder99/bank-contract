from fastapi import APIRouter, HTTPException
from app.db.pg import get_conn, put_conn

router = APIRouter()

@router.get("/status/{doc_id}")
def doc_status(doc_id: str):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT doc_id::text, sha256, status, created_at FROM documents WHERE doc_id=%s",
                (doc_id,),
            )
            d = cur.fetchone()
            if not d:
                raise HTTPException(status_code=404, detail="doc_id not found")

            cur.execute("SELECT count(*) FROM chunks WHERE doc_id=%s", (doc_id,))
            chunk_count = int(cur.fetchone()[0])

            cur.execute(
                """
                SELECT embedding_model, os_index_name, faiss_index_uri, id_map_uri, created_at
                FROM document_indexes
                WHERE doc_id=%s
                ORDER BY created_at DESC
                LIMIT 5
                """,
                (doc_id,),
            )
            indexes = cur.fetchall()

            cur.execute(
                """
                SELECT r.run_id::text, cp.pack_name, cp.pack_version, r.status, r.created_at, r.completed_at
                FROM runs r
                JOIN clause_packs cp ON r.pack_id = cp.pack_id
                WHERE r.doc_id=%s
                ORDER BY r.created_at DESC
                LIMIT 10
                """,
                (doc_id,),
            )
            runs = cur.fetchall()

        return {
            "doc": {
                "doc_id": d[0],
                "sha256": d[1],
                "status": d[2],
                "created_at": d[3].isoformat() if d[3] else None,
            },
            "chunks": {"count": chunk_count},
            "indexes": [
                {
                    "embedding_model": r[0],
                    "os_index_name": r[1],
                    "faiss_index_uri": r[2],
                    "id_map_uri": r[3],
                    "created_at": r[4].isoformat() if r[4] else None,
                }
                for r in indexes
            ],
            "runs": [
                {
                    "run_id": r[0],
                    "pack_name": r[1],
                    "pack_version": r[2],
                    "status": r[3],
                    "created_at": r[4].isoformat() if r[4] else None,
                    "completed_at": r[5].isoformat() if r[5] else None,
                }
                for r in runs
            ],
        }

    finally:
        put_conn(conn)
