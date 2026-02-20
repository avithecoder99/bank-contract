# services/api/app/routes/health.py

import os
import time
from fastapi import APIRouter
import redis
from minio import Minio

from app.db.pg import get_conn, put_conn
from app.search.opensearch_client import get_os

router = APIRouter()


def _ok(result: dict) -> dict:
    result["ok"] = True
    return result


def _fail(result: dict, err: str) -> dict:
    result["ok"] = False
    result["error"] = err
    return result


def _parse_s3_endpoint(endpoint_url: str) -> tuple[str, bool]:
    """
    Converts S3 endpoint URL to MinIO client endpoint + secure flag.
    Examples:
      http://127.0.0.1:9000 -> ("127.0.0.1:9000", False)
      https://minio.local:9000 -> ("minio.local:9000", True)
    """
    endpoint_url = (endpoint_url or "").strip()
    secure = endpoint_url.lower().startswith("https://")
    endpoint = endpoint_url.replace("http://", "").replace("https://", "")
    endpoint = endpoint.strip().rstrip("/")
    return endpoint, secure


@router.get("/health")
def health():
    out = {"timestamp": time.time()}

    # 1) Postgres (use app pool)
    t0 = time.time()
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                _ = cur.fetchone()
        finally:
            put_conn(conn)
        out["postgres"] = _ok({"latency_ms": int((time.time() - t0) * 1000)})
    except Exception as e:
        out["postgres"] = _fail({"latency_ms": int((time.time() - t0) * 1000)}, str(e))

    # 2) OpenSearch
    t0 = time.time()
    try:
        os_client = get_os()
        _ = os_client.info()
        out["opensearch"] = _ok({"latency_ms": int((time.time() - t0) * 1000)})
    except Exception as e:
        out["opensearch"] = _fail({"latency_ms": int((time.time() - t0) * 1000)}, str(e))

    # 3) MinIO / S3 (use SAME env vars as the rest of the app: S3_*)
    t0 = time.time()
    try:
        s3_url = os.getenv("S3_ENDPOINT_URL", "http://127.0.0.1:9000")
        endpoint, secure = _parse_s3_endpoint(s3_url)

        access = os.getenv("S3_ACCESS_KEY", "minioadmin")
        secret = os.getenv("S3_SECRET_KEY", "minioadmin")
        bucket = os.getenv("S3_BUCKET", "contracts")

        m = Minio(endpoint, access_key=access, secret_key=secret, secure=secure)
        exists = m.bucket_exists(bucket)

        out["minio"] = _ok({
            "endpoint": s3_url,
            "bucket": bucket,
            "bucket_exists": bool(exists),
            "latency_ms": int((time.time() - t0) * 1000),
        })
    except Exception as e:
        out["minio"] = _fail({"latency_ms": int((time.time() - t0) * 1000)}, str(e))

    # 4) Redis
    t0 = time.time()
    try:
        host = os.getenv("REDIS_HOST", "127.0.0.1")
        port = int(os.getenv("REDIS_PORT", "6379"))
        r = redis.Redis(host=host, port=port, decode_responses=True)
        pong = r.ping()
        out["redis"] = _ok({"ping": bool(pong), "latency_ms": int((time.time() - t0) * 1000)})
    except Exception as e:
        out["redis"] = _fail({"latency_ms": int((time.time() - t0) * 1000)}, str(e))

    out["ok"] = all([
        out.get("postgres", {}).get("ok"),
        out.get("opensearch", {}).get("ok"),
        out.get("minio", {}).get("ok"),
        out.get("redis", {}).get("ok"),
    ])

    return out
