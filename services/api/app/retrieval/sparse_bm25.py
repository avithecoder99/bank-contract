from app.search.opensearch_client import get_os

def bm25_search(index_name: str, doc_id: str, query: str, top_k: int = 20):
    os_client = get_os()
    body = {
        "size": top_k,
        "query": {
            "bool": {
                "must": [
                    {"match": {"text": {"query": query}}}
                ],
                "filter": [
                    {"term": {"doc_id": doc_id}}
                ]
            }
        }
    }
    resp = os_client.search(index=index_name, body=body)
    hits = resp.get("hits", {}).get("hits", [])
    results = []
    for h in hits:
        results.append({
            "chunk_id": h["_id"],
            "score": float(h["_score"]),
            "source": "bm25"
        })
    return results
