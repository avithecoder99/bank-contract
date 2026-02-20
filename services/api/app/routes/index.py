# services/api/app/routes/index.py

import os
from fastapi import APIRouter, HTTPException
from opensearchpy.helpers import bulk

from app.db.pg import get_conn, put_conn
from app.search.opensearch_client import get_os, ensure_chunks_index
from app.indexing.embeddings_faiss import build_and_store_faiss
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


@router.post("/index/{doc_id}")
def index_document(doc_id: str):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT storage_uri, status, sha256 FROM documents WHERE doc_id=%s", (doc_id,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="doc_id not found")
            storage_uri, status, sha256 = row

            cur.execute(
                """
                SELECT chunk_id::text, chunk_index, section_path, page_start, page_end, text, metadata
                FROM chunks
                WHERE doc_id=%s
                ORDER BY chunk_index
                """,
                (doc_id,),
            )
            chunks = cur.fetchall()

        if not chunks:
            raise HTTPException(status_code=400, detail="No chunks found. Run /api/process/{doc_id} first.")

        # OpenSearch index (BM25)
        index_name = os.getenv("OS_INDEX_NAME", "contract_chunks_v1")
        ensure_chunks_index(index_name)
        os_client = get_os()

        # ✅ idempotent indexing: delete previous OpenSearch docs for this doc_id
        try:
            os_client.delete_by_query(
                index=index_name,
                body={"query": {"term": {"doc_id": doc_id}}},
                conflicts="proceed",
                refresh=True,
            )
        except Exception:
            # safe if index doesn't exist yet or on first-time indexing
            pass

        actions = []
        chunk_ids = []
        texts = []

        for (chunk_id, chunk_index, section_path, page_start, page_end, text, metadata) in chunks:
            actions.append({
                "_op_type": "index",
                "_index": index_name,
                "_id": chunk_id,
                "doc_id": doc_id,
                "chunk_id": chunk_id,
                "chunk_index": chunk_index,
                "section_path": section_path,
                "page_start": page_start,
                "page_end": page_end,
                "text": text,
                "metadata": metadata,
            })
            chunk_ids.append(chunk_id)
            texts.append(text)

        bulk(os_client, actions, request_timeout=120)
        os_client.indices.refresh(index=index_name)

        # FAISS index (dense)
        extracted_prefix_uri = f"s3://contracts/derived/{sha256}"
        faiss_uri, id_map_uri = build_and_store_faiss(
            doc_id=doc_id,
            chunk_ids=chunk_ids,
            texts=texts,
            extracted_prefix_uri=extracted_prefix_uri
        )

        # Store registry + update doc status
        conn2 = get_conn()
        try:
            with conn2.cursor() as cur2:
                cur2.execute("UPDATE documents SET status='INDEXED' WHERE doc_id=%s", (doc_id,))
                cur2.execute(
                    """
                    INSERT INTO document_indexes (doc_id, embedding_model, faiss_index_uri, id_map_uri, os_index_name)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (doc_id, embedding_model, os_index_name)
                    DO UPDATE SET faiss_index_uri=EXCLUDED.faiss_index_uri,
                                  id_map_uri=EXCLUDED.id_map_uri,
                                  created_at=now()
                    """,
                    (doc_id, os.getenv("EMBEDDING_MODEL", "intfloat/e5-base-v2"), faiss_uri, id_map_uri, index_name),
                )
            conn2.commit()
        finally:
            put_conn(conn2)

        log.info("doc_indexed", doc_id=doc_id, os_index=index_name, faiss_uri=faiss_uri)

        return {
            "doc_id": doc_id,
            "os_index_name": index_name,
            "chunks_indexed": len(chunks),
            "faiss_index_uri": faiss_uri,
            "id_map_uri": id_map_uri,
            "status": "INDEXED"
        }

    finally:
        put_conn(conn)
