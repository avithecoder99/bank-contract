from fastapi import APIRouter, HTTPException
from psycopg2.extras import Json

from app.db.pg import get_conn, put_conn
from app.storage.object_store import download_bytes, upload_text
from app.utils.parse_and_chunk import extract_pages_from_pdf, build_clause_chunks, find_cross_refs, normalize_text
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


@router.post("/process/{doc_id}")
def process_document(doc_id: str):
    """
    Pipeline Step 5:
    - Load document row
    - Download file from MinIO (storage_uri)
    - Parse PDF (for now) -> text by page
    - Clause-aware chunking
    - Insert chunks + xref links
    - Update document status -> CHUNKED
    """
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT doc_id, filename, content_type, storage_uri, status FROM documents WHERE doc_id=%s",
                (doc_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="doc_id not found")
            _doc_id, filename, content_type, storage_uri, status = row

        # Download bytes
        raw = download_bytes(storage_uri)

        # Parse PDF only for now (DOCX later)
        if (content_type and "pdf" in content_type.lower()) or filename.lower().endswith(".pdf"):
            pages = extract_pages_from_pdf(raw)
        else:
            raise HTTPException(status_code=400, detail="Only PDF supported in Step 5 (DOCX next)")

        chunks, page_map = build_clause_chunks(pages)

        # (Optional) store extracted text for debugging/traceability
        derived_prefix = storage_uri.replace("/raw/", "/derived/").rsplit("/", 1)[0] + "/"
        full_text = normalize_text("\n\n".join(p.text for p in pages))
        extracted_uri = upload_text(f"{derived_prefix}", full_text)

        # Insert chunks
        chunk_id_by_section_num = {}
        inserted = 0

        
        with conn.cursor() as cur:
            # mark doc as PARSED while we work
            cur.execute("UPDATE documents SET status='PARSED' WHERE doc_id=%s", (doc_id,))
            # delete links first, then chunks (or just chunks since links cascade, but keep explicit)
            cur.execute("DELETE FROM chunk_links WHERE doc_id=%s", (doc_id,))
            cur.execute("DELETE FROM chunks WHERE doc_id=%s", (doc_id,))
            # Optional but good: if you reprocess, any old index registry is stale
            cur.execute("DELETE FROM document_indexes WHERE doc_id=%s", (doc_id,))

            for ch in chunks:
                cur.execute(
                    """
                    INSERT INTO chunks
                      (doc_id, chunk_index, section_path, page_start, page_end, char_start, char_end, text, metadata)
                    VALUES
                      (%s, %s, %s, %s, %s, NULL, NULL, %s, %s::jsonb)
                    RETURNING chunk_id;
                    """,
                    (
                        doc_id,
                        ch.chunk_index,
                        ch.section_path,
                        ch.page_start,
                        ch.page_end,
                        ch.text,
                        Json(
                            {
                                "parser": "pymupdf",
                                "extracted_uri": extracted_uri,
                                "section_num": ch.section_num,
                                "section_title": ch.section_title,
                            }
                        ),
                    ),
                )
                chunk_id = cur.fetchone()[0]
                inserted += 1

                if ch.section_num:
                    # map top-level section num to chunk id for link building
                    chunk_id_by_section_num[ch.section_num] = chunk_id

            # Build xref links if we can resolve targets
            links = 0
            cur.execute("SELECT chunk_id, text, metadata FROM chunks WHERE doc_id=%s", (doc_id,))
            all_chunks = cur.fetchall()

            for chunk_id, text, metadata in all_chunks:
                refs = find_cross_refs(text or "")
                for r in refs:
                    dst = chunk_id_by_section_num.get(r)
                    if dst and dst != chunk_id:
                        cur.execute(
                            """
                            INSERT INTO chunk_links (doc_id, src_chunk_id, dst_chunk_id, link_type, anchor_text)
                            VALUES (%s, %s, %s, %s, %s)
                            """,
                            (doc_id, chunk_id, dst, "xref", f"Section {r}"),
                        )
                        links += 1

            # mark doc as CHUNKED
            cur.execute("UPDATE documents SET status='CHUNKED' WHERE doc_id=%s", (doc_id,))

        conn.commit()

        log.info("doc_processed", doc_id=doc_id, chunks=inserted, links=links, extracted_uri=extracted_uri)

        return {
            "doc_id": doc_id,
            "chunks_inserted": inserted,
            "xref_links_created": links,
            "extracted_text_uri": extracted_uri,
            "status": "CHUNKED",
        }

    finally:
        put_conn(conn)
