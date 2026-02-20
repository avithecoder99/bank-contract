import os
from fastapi import FastAPI
from dotenv import load_dotenv

from app.routes.upload import router as upload_router
from app.storage.s3 import ensure_bucket
from app.db.pg import init_pool
from app.routes.process import router as process_router
from app.routes.index import router as index_router
from app.routes.retrieve import router as retrieve_router
from app.routes.run_pack import router as run_pack_router
from app.routes.packs import router as packs_router
from app.routes.results import router as results_router
from app.routes.ui import router as ui_router
from app.routes.packs_upload import router as packs_upload_router
from app.routes.pipeline import router as pipeline_router
from app.routes.status import router as status_router
from app.routes.health import router as health_router
from app.routes.metrics import router as metrics_router
from app.middleware.metrics_middleware import MetricsMiddleware




load_dotenv()

app = FastAPI(title=os.getenv("APP_NAME", "bank-contract-ai-api"))

@app.on_event("startup")
def startup():
    init_pool()
    ensure_bucket()

app.add_middleware(MetricsMiddleware)
app.include_router(upload_router, prefix="/api")
app.include_router(process_router, prefix="/api")
app.include_router(index_router, prefix="/api")
app.include_router(retrieve_router, prefix="/api")
app.include_router(run_pack_router, prefix="/api")
app.include_router(packs_router, prefix="/api")
app.include_router(results_router, prefix="/api")
app.include_router(ui_router)
app.include_router(packs_upload_router, prefix="/api")
app.include_router(pipeline_router, prefix="/api")
app.include_router(status_router, prefix="/api")
app.include_router(health_router, prefix="/api")
app.include_router(metrics_router, prefix="/api")








