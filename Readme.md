# Bank Contract Clause Intelligence (Offline RAG Demo)

An end-to-end, **fully offline**  contract clause analysis system for banking procurement/legal review.

It ingests vendor contracts (PDF/DOCX), chunks + indexes content using **hybrid retrieval** (BM25 + dense embeddings), evaluates clause packs (YAML) to determine whether required clauses exist, and surfaces evidence spans + risk outcomes in a simple UI.

---

## 1) What this system does (Business Overview)

### Primary users
- **Procurement analysts**
- **Legal / Contract reviewers**
- **Vendor risk teams**
- **Compliance teams**

### Business goal
Contracts are long and legal-heavy. Reviewers need to quickly answer:
- Does this contract contain required bank clauses?
- Are any clauses missing or weak?
- What is the evidence (exact sentence) supporting the decision?
- What is the risk severity if missing?

This system provides an automated first-pass review with:
- Clause presence decisions: `PRESENT / PARTIAL / AMBIGUOUS / ABSENT`
- Risk levels: `LOW / MEDIUM / HIGH`
- Evidence sentences + source page/section
- Monitoring metrics and operational health

---

## 2) Key features

### Document pipeline
- Upload contract → stored in MinIO (S3-compatible)
- Extract and chunk (semantic chunking + overlap)
- Store chunks + metadata in Postgres
- Hybrid indexing:
  - **BM25** in OpenSearch
  - **Dense embeddings + FAISS** locally (offline)

### Clause packs (YAML)
- Upload new clause pack YAML at runtime
- Automatically loaded into Postgres
- UI dropdown shows available packs
- Run pack: evaluates each clause hypothesis and returns evidence + decisions

### Retrieval + evaluation
- Hybrid retrieval + RRF fusion + reranking
- Clause decision uses:
  - evidence scores (top sentence confidence)
  - optional checklist scoring (“must-have elements”, keywords)
  - optional narrator (Mistral) later (does not affect decision)

### UI features
- Upload contract
- Process / Index / Run Pack
- One-click full pipeline
- Upload clause pack YAML
- View results with evidence expand/collapse
- Health check panel
- Monitoring dashboard panel
- Clear metrics (last run / last 24h / all)

---

## 3) Offline AI Models used

### Dense embedding model (offline)
- `intfloat/e5-base-v2`
  - strong general semantic embeddings
  - fits local laptop GPU/RAM
  - good accuracy/latency tradeoff

### Reranker model (offline)
- `BAAI/bge-reranker-base`

### Optional (future) NLI model
- If enabled, use fully local cached models only.
- By default, this demo avoids NLI to ensure bank-style offline behavior.

### Optional narrator (future)
- Mistral hosted internally (vLLM/TGI)
- Used ONLY for explanation; decisions remain deterministic.

---

## 4) Tech stack

### Backend
- Python 3.11+ (works on Windows)
- FastAPI + Uvicorn
- psycopg2 (Postgres)
- OpenSearch (BM25)
- FAISS (dense retrieval)
- SentenceTransformers / Transformers (offline models)

### Infra (local)
- Docker Compose:
  - Postgres
  - OpenSearch + Dashboards
  - MinIO
  - Redis

### Storage
- MinIO object storage for raw/derived files (S3 compatible)
- Postgres tables for contracts, chunks, clause packs, results, metrics

### Monitoring
- `/api/health`
- `/api/metrics/summary`
- `/api/metrics/clear`

---

## 5) System Architecture (High Level)

1. Upload contract (UI → `/api/upload`)
2. Store file in MinIO (`s3://contracts/raw/...`)
3. Process contract (`/api/process/{doc_id}`)
   - extract text, chunk, store chunks in Postgres
4. Index contract (`/api/index/{doc_id}`)
   - BM25 → OpenSearch
   - Dense embeddings → FAISS
5. Run clause pack (`/api/run/{doc_id}/{pack_name}/{pack_version}`)
   - clause hypothesis used as query
   - retrieve evidence
   - decide clause presence + risk
   - store results + evidence spans
6. Dashboard
   - operational health + metrics + proxy retrieval metrics

---

## 6) Setup & Run (Local Development)

### 6.1 Create venv + install Python deps
From repo root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt


6.2 Start local infrastructure
cd infra
docker compose up -d
cd ..

6.3 Initialize Postgres schema
Get-Content infra\sql\001_init_schema.sql | docker exec -i contract_postgres psql -U demo_user -d contracts_db -v ON_ERROR_STOP=1


Verify:

docker exec -it contract_postgres psql -U demo_user -d contracts_db -c "\dt"

6.4 Load clause pack(s)
python scripts\load_clause_pack.py --path clause_packs\vendor_saas_v1.yaml


(Optional v2)

python scripts\load_clause_pack.py --path clause_packs\vendor_saas_v2_clause_pack.yaml

6.5 Run API
cd services\api
uvicorn app.main:app --host 127.0.0.1 --port 8000

6.6 Open UI

Visit:

http://127.0.0.1:8000/
 (UI)

http://127.0.0.1:8000/docs
 (Swagger)

7) Usage (UI workflow)
Step-by-step

Upload contract (Vendor, Type, Jurisdiction)

Click Process

Click Index

Select Clause Pack

Click Run Pack

Review results + evidence

One-click full review

Upload contract

Click Run Full Review

Upload clause pack

Upload YAML clause pack

It becomes visible in dropdown after refresh

8) API Endpoints (Quick Reference)
Documents

POST /api/upload (multipart)

POST /api/process/{doc_id}

POST /api/index/{doc_id}

GET /api/status/{doc_id}

Clause packs

GET /api/packs

POST /api/packs/upload (YAML)

Run + results

POST /api/run/{doc_id}/{pack_name}/{pack_version}

POST /api/pipeline/{doc_id}/{pack_name}/{pack_version}

GET /api/runs/{run_id}

Health + metrics

GET /api/health

GET /api/metrics/summary?hours=24

POST /api/metrics/clear?mode=last_run|last_24h|all&token=...

9) Monitoring Dashboard Metrics (What they mean)
Operational metrics

Docs processed (window)

Runs executed (window)

API error rate (5xx)

Endpoint latency: p50 / p95

Retrieval proxy metrics (no ground truth required)

Evidence coverage: clauses with >=1 evidence sentence

Ambiguity rate: AMBIGUOUS / total

Required failed: required clauses not PRESENT

HIGH not present: HIGH severity clauses not PRESENT

Avg top1 score: confidence of best evidence

True retrieval metrics like Recall@K / NDCG / MRR require labeled ground-truth relevance sets and can be added later.

10) Safety and Compliance Notes (Bank Style)

No third-party LLMs or hosted embedding APIs

All embedding/reranking runs locally

MinIO used for internal object storage

Postgres stores audit events and clause evaluation traces

Clear metrics is protected by env toggle + token

11) Deployment (to be done later)

We will implement Step 11.1 later:

Full Docker packaging for API + UI

One compose file for infra + app

Stable persistence volumes

Production env separation

12) Troubleshooting
relation "document_indexes" does not exist

You didn’t run the DB init SQL after deleting volumes:

Get-Content infra\sql\001_init_schema.sql | docker exec -i contract_postgres psql -U demo_user -d contracts_db -v ON_ERROR_STOP=1

OpenSearch 401 AuthenticationException

Make sure .env password matches compose:

OS_USER=admin

OS_PASSWORD=...

MinIO SignatureDoesNotMatch

Ensure .env keys match MinIO root user/password:

S3_ACCESS_KEY

S3_SECRET_KEY
and bucket exists: contracts

Clause pack not visible in dropdown

After upload pack, UI auto-refreshes packs, but if it doesn’t:

Refresh browser

Click refresh packs (or reload UI)

13) License

Demo-only; intended for interview showcase and internal prototypes.