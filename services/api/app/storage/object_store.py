import os
from urllib.parse import urlparse
from app.storage.s3 import get_s3

def parse_s3_uri(uri: str) -> tuple[str, str]:
    # expects: s3://bucket/key
    u = urlparse(uri)
    if u.scheme != "s3":
        raise ValueError(f"Unsupported storage_uri scheme: {u.scheme}")
    bucket = u.netloc
    key = u.path.lstrip("/")
    return bucket, key

def download_bytes(storage_uri: str) -> bytes:
    s3 = get_s3()
    bucket, key = parse_s3_uri(storage_uri)
    obj = s3.get_object(Bucket=bucket, Key=key)
    return obj["Body"].read()

def upload_text(storage_uri_prefix: str, text: str, content_type: str = "text/plain") -> str:
    # storage_uri_prefix: e.g., s3://contracts/derived/<doc_id>/
    bucket, prefix = parse_s3_uri(storage_uri_prefix)
    s3 = get_s3()
    key = f"{prefix.rstrip('/')}/extracted.txt"
    s3.put_object(Bucket=bucket, Key=key, Body=text.encode("utf-8"), ContentType=content_type)
    return f"s3://{bucket}/{key}"

