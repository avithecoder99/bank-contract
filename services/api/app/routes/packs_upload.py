import yaml
from fastapi import APIRouter, UploadFile, File, HTTPException
from psycopg2.extras import Json

from app.db.pg import get_conn, put_conn

router = APIRouter()

def _validate_pack(doc: dict) -> None:
    if not isinstance(doc, dict):
        raise HTTPException(400, "Invalid YAML format")
    for k in ("pack_name", "pack_version", "clauses"):
        if k not in doc:
            raise HTTPException(400, f"Missing required field: {k}")
    if not isinstance(doc["clauses"], list) or len(doc["clauses"]) == 0:
        raise HTTPException(400, "clauses must be a non-empty list")

@router.post("/packs/upload")
async def upload_pack(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith((".yml", ".yaml")):
        raise HTTPException(400, "Upload a .yml/.yaml file")

    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Empty file")
    if len(raw) > 2_000_000:
        raise HTTPException(400, "File too large (max 2MB)")

    try:
        doc = yaml.safe_load(raw.decode("utf-8"))
    except Exception as e:
        raise HTTPException(400, f"YAML parse error: {e}")

    _validate_pack(doc)

    pack_name = str(doc["pack_name"])
    pack_version = str(doc["pack_version"])
    description = str(doc.get("description", "") or "")

    clauses = doc["clauses"]

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # Upsert pack
            cur.execute(
                """
                INSERT INTO clause_packs (pack_name, pack_version, description)
                VALUES (%s, %s, %s)
                ON CONFLICT (pack_name, pack_version)
                DO UPDATE SET description=EXCLUDED.description, created_at=now()
                RETURNING pack_id::text;
                """,
                (pack_name, pack_version, description),
            )
            pack_id = cur.fetchone()[0]

            upserted = 0
            for c in clauses:
                if not isinstance(c, dict):
                    continue
                clause_key = c.get("key")
                clause_name = c.get("name", clause_key)
                required = bool(c.get("required", True))
                severity = (c.get("severity", "MEDIUM") or "MEDIUM").upper()
                hypothesis = c.get("hypothesis") or c.get("query") or c.get("description")

                if not clause_key or not hypothesis:
                    raise HTTPException(400, f"Each clause must have 'key' and 'hypothesis'. Bad clause: {c}")

                config = c.get("config", {}) or {}

                # Upsert clause
                cur.execute(
                    """
                    INSERT INTO clauses (pack_id, clause_key, clause_name, hypothesis, severity, required, config)
                    VALUES (%s::uuid, %s, %s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (pack_id, clause_key)
                    DO UPDATE SET clause_name=EXCLUDED.clause_name,
                                 hypothesis=EXCLUDED.hypothesis,
                                 severity=EXCLUDED.severity,
                                 required=EXCLUDED.required,
                                 config=EXCLUDED.config,
                                 created_at=now()
                    RETURNING clause_id::text;
                    """,
                    (pack_id, clause_key, clause_name, hypothesis, severity, required, Json(config)),
                )
                _ = cur.fetchone()
                upserted += 1

        conn.commit()

        return {
            "pack": {"name": pack_name, "version": pack_version, "description": description},
            "pack_id": pack_id,
            "clauses_upserted": upserted
        }

    finally:
        put_conn(conn)
