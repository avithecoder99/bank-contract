from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.routes.process import process_document
from app.routes.index import index_document
from app.routes.run_pack import run_clause_pack, RunRequest
from app.utils.logging import init_logging

router = APIRouter()
log = init_logging()


class PipelineRequest(BaseModel):
    # reserved (future): override params, dry_run, etc.
    pass


@router.post("/pipeline/{doc_id}/{pack_name}/{pack_version}")
def run_pipeline(doc_id: str, pack_name: str, pack_version: str, req: PipelineRequest | None = None):
    """
    One-click demo pipeline:
      1) Process doc into chunks
      2) Index into OpenSearch (BM25) + FAISS (dense)
      3) Run selected clause pack
    Returns run_id + summary.
    """
    try:
        p = process_document(doc_id)
        i = index_document(doc_id)
        r = run_clause_pack(doc_id, pack_name, pack_version, RunRequest())
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Pipeline failed: {e}")

    run_id = r.get("run_id")
    log.info("pipeline_done", doc_id=doc_id, run_id=run_id, pack=f"{pack_name}:{pack_version}")

    return {
        "doc_id": doc_id,
        "pack": {"name": pack_name, "version": pack_version},
        "processed": p,
        "indexed": i,
        "run_id": run_id
    }
