import os
import hashlib
from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from psycopg2.extras import Json

from app.db.pg import get_conn, put_conn
from app.storage.s3 import get_s3, ensure_bucket
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


def sha256_bytes(data: bytes) -> str:
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


@router.post("/upload")
async def upload_contract(
    file: UploadFile = File(...),
    vendor_name: str | None = Form(None),
    contract_type: str | None = Form(None),
    jurisdiction: str | None = Form(None),
    doc_version: str = Form("v1"),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")

    raw = await file.read()
    if len(raw) == 0:
        raise HTTPException(status_code=400, detail="Empty file")

    digest = sha256_bytes(raw)

    # Store to MinIO
    bucket = ensure_bucket()
    s3 = get_s3()
    key = f"raw/{digest}/{file.filename}"
    s3.put_object(Bucket=bucket, Key=key, Body=raw, ContentType=file.content_type or "application/octet-stream")
    storage_uri = f"s3://{bucket}/{key}"

    # Insert document row (dedupe via sha256)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO documents (filename, content_type, vendor_name, contract_type, jurisdiction, doc_version, sha256, storage_uri, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'UPLOADED')
                ON CONFLICT (sha256) DO UPDATE
                  SET updated_at = now()
                RETURNING doc_id, status, created_at;
                """,
                (file.filename, file.content_type, vendor_name, contract_type, jurisdiction, doc_version, digest, storage_uri),
            )
            doc_id, status, created_at = cur.fetchone()
        conn.commit()
    finally:
        put_conn(conn)

    log.info("doc_uploaded", doc_id=str(doc_id), sha256=digest, storage_uri=storage_uri)

    return {
        "doc_id": str(doc_id),
        "status": status,
        "sha256": digest,
        "storage_uri": storage_uri,
        "created_at": created_at.isoformat(),
    }
