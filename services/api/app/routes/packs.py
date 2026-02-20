from fastapi import APIRouter
from app.db.pg import get_conn, put_conn

router = APIRouter()

@router.get("/packs")
def list_packs():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pack_name, pack_version, description FROM clause_packs ORDER BY pack_name, pack_version")
            rows = cur.fetchall()
        return [{"name": r[0], "version": r[1], "description": r[2]} for r in rows]
    finally:
        put_conn(conn)
