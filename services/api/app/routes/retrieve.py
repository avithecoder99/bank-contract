import os
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.db.pg import get_conn, put_conn
from app.retrieval.dense_faiss import dense_search
from app.retrieval.sparse_bm25 import bm25_search
from app.retrieval.fusion import rrf_fuse
from app.retrieval.reranker import rerank
from app.utils.parse_and_chunk import sentence_split
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


class RetrieveRequest(BaseModel):
    query: str


@router.post("/retrieve/{doc_id}")
def retrieve(doc_id: str, req: RetrieveRequest):
    query = req.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Empty query")

    top_dense = int(os.getenv("TOPK_DENSE", "20"))
    top_bm25 = int(os.getenv("TOPK_BM25", "20"))
    top_fused = int(os.getenv("TOPK_FUSED", "30"))
    top_rerank = int(os.getenv("TOPK_RERANK", "10"))
    top_sentences = int(os.getenv("TOP_SENTENCES", "3"))
    rerank_bs = int(os.getenv("RERANKER_BATCH_SIZE", "16"))
    os_index = os.getenv("OS_INDEX_NAME", "contract_chunks_v1")
    embed_model = os.getenv("EMBEDDING_MODEL", "intfloat/e5-base-v2")

    # Fetch FAISS/index registry for this doc
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT faiss_index_uri, id_map_uri, os_index_name
                FROM document_indexes
                WHERE doc_id=%s AND embedding_model=%s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (doc_id, embed_model),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=400, detail="No index found for this doc_id. Run /api/index/{doc_id} first.")
            faiss_uri, id_map_uri, os_index_name = row
            os_index = os_index_name or os_index

        # 1) Dense retrieval
        dense = dense_search(faiss_uri, id_map_uri, query, top_k=top_dense)

        # 2) BM25 retrieval
        bm25 = bm25_search(os_index, doc_id, query, top_k=top_bm25)

        # 3) Fuse (RRF)
        fused = rrf_fuse(dense, bm25, top_n=top_fused)

        # Pull candidate texts from DB for reranking
        candidate_ids = [f["chunk_id"] for f in fused]
        if not candidate_ids:
            return {"doc_id": doc_id, "query": query, "results": [], "evidence_sentences": []}

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT chunk_id::text, section_path, page_start, page_end, text
                FROM chunks
                WHERE doc_id=%s AND chunk_id = ANY(%s::uuid[])
                """,
                (doc_id, candidate_ids),
            )
            rows = cur.fetchall()

        by_id = {r[0]: {"chunk_id": r[0], "section_path": r[1], "page_start": r[2], "page_end": r[3], "text": r[4]} for r in rows}

        candidates = []
        for f in fused:
            cid = f["chunk_id"]
            if cid in by_id:
                candidates.append({
                    **by_id[cid],
                    "fused_score": f["score"],
                    "source": f["source"],
                })

        # 4) Rerank (cross encoder)
        reranked = rerank(query, candidates, batch_size=rerank_bs)[:top_rerank]

        # 5) Sentence evidence extraction (top 2–3 sentences overall)
        sentence_pool = []
        for item in reranked:
            sents = sentence_split(item["text"])
            for s in sents:
                if len(s) < 15:
                    continue
                sentence_pool.append({
                    "chunk_id": item["chunk_id"],
                    "section_path": item["section_path"],
                    "page_start": item["page_start"],
                    "page_end": item["page_end"],
                    "sentence": s,
                })

        # Rerank sentences too (more precise evidence)
        # We reuse the chunk reranker by treating each sentence as a "doc"
        sent_candidates = [{"chunk_id": x["chunk_id"], "text": x["sentence"], **x} for x in sentence_pool]
        sent_reranked = rerank(query, sent_candidates, batch_size=rerank_bs)
        evidence = [{
            "chunk_id": s["chunk_id"],
            "section_path": s["section_path"],
            "page_start": s["page_start"],
            "page_end": s["page_end"],
            "sentence": s["sentence"],
            "score": s["reranker_score"],
        } for s in sent_reranked[:top_sentences]]

        log.info("retrieve_done", doc_id=doc_id, query=query, dense=len(dense), bm25=len(bm25), fused=len(fused), reranked=len(reranked))

        return {
            "doc_id": doc_id,
            "query": query,
            "top_chunks": [
                {
                    "chunk_id": r["chunk_id"],
                    "section_path": r["section_path"],
                    "page_start": r["page_start"],
                    "page_end": r["page_end"],
                    "source": r["source"],
                    "fused_score": r["fused_score"],
                    "reranker_score": r["reranker_score"],
                }
                for r in reranked
            ],
            "evidence_sentences": evidence
        }

    finally:
        put_conn(conn)
