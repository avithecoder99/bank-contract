import os
from opensearchpy import OpenSearch

_client = None

def get_os():
    global _client
    if _client is None:
        host = os.getenv("OS_HOST", "127.0.0.1")
        port = int(os.getenv("OS_PORT", "9200"))
        user = os.getenv("OS_USER", "admin")
        pwd  = os.getenv("OS_PASSWORD", "Admin@123456")
        use_ssl = os.getenv("OS_USE_SSL", "true").lower() == "true"
        verify = os.getenv("OS_VERIFY_CERTS", "false").lower() == "true"

        _client = OpenSearch(
            hosts=[{"host": host, "port": port}],
            http_auth=(user, pwd),
            use_ssl=use_ssl,
            verify_certs=verify,
            ssl_assert_hostname=False,
            ssl_show_warn=False,
            timeout=60,
            max_retries=3,
            retry_on_timeout=True,
        )
    return _client

def ensure_chunks_index(index_name: str):
    os_client = get_os()
    if os_client.indices.exists(index=index_name):
        return

    body = {
        "settings": {
            "index": {
                "number_of_shards": 1,
                "number_of_replicas": 0
            }
        },
        "mappings": {
            "properties": {
                "doc_id": {"type": "keyword"},
                "chunk_id": {"type": "keyword"},
                "chunk_index": {"type": "integer"},
                "section_path": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                "page_start": {"type": "integer"},
                "page_end": {"type": "integer"},
                "text": {"type": "text"},
                "metadata": {"type": "object", "enabled": True}
            }
        }
    }
    os_client.indices.create(index=index_name, body=body)
