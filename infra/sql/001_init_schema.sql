-- 001_init_schema.sql
-- Core schema for contract clause intelligence (local/on-prem demo, prod-style)

BEGIN;

-- Extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Enums
DO $$ BEGIN
  CREATE TYPE doc_status AS ENUM ('UPLOADED','PARSED','CHUNKED','INDEXED','FAILED');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
  CREATE TYPE run_status AS ENUM ('QUEUED','RUNNING','COMPLETED','FAILED');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
  CREATE TYPE clause_decision AS ENUM ('PRESENT','ABSENT','PARTIAL','AMBIGUOUS');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
  CREATE TYPE risk_level AS ENUM ('LOW','MEDIUM','HIGH');
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- Documents: one row per uploaded contract version
CREATE TABLE IF NOT EXISTS documents (
  doc_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  filename         TEXT NOT NULL,
  content_type     TEXT,
  vendor_name      TEXT,
  contract_type    TEXT,
  jurisdiction     TEXT,
  doc_version      TEXT DEFAULT 'v1',
  sha256           TEXT UNIQUE,                 -- dedupe / trace
  storage_uri      TEXT NOT NULL,               -- e.g., s3://contracts/raw/<doc_id>.pdf
  status           doc_status NOT NULL DEFAULT 'UPLOADED',
  error_message    TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_vendor ON documents(vendor_name);
CREATE INDEX IF NOT EXISTS idx_documents_contract_type ON documents(contract_type);

-- Chunks: clause/section-aware segments (with offsets for highlighting)
CREATE TABLE IF NOT EXISTS chunks (
  chunk_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  doc_id           UUID NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  chunk_index      INT NOT NULL,                -- ordering within doc
  section_path     TEXT,                        -- e.g., "10.2 Confidentiality > (a) Definition"
  page_start       INT,
  page_end         INT,
  char_start       INT,                         -- offsets within extracted full text (optional)
  char_end         INT,
  text             TEXT NOT NULL,
  metadata         JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_chunks_doc_idx ON chunks(doc_id, chunk_index);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_section ON chunks(section_path);
CREATE INDEX IF NOT EXISTS idx_chunks_metadata_gin ON chunks USING GIN (metadata);

-- Optional: PostgreSQL full-text (helps debugging / fallback search)
ALTER TABLE chunks
  ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(text,''))) STORED;

CREATE INDEX IF NOT EXISTS idx_chunks_tsv_gin ON chunks USING GIN (tsv);

-- Chunk links: cross-reference edges (e.g., "see Section 12.4")
CREATE TABLE IF NOT EXISTS chunk_links (
  link_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  doc_id           UUID NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  src_chunk_id     UUID NOT NULL REFERENCES chunks(chunk_id) ON DELETE CASCADE,
  dst_chunk_id     UUID NOT NULL REFERENCES chunks(chunk_id) ON DELETE CASCADE,
  link_type        TEXT NOT NULL,               -- e.g., "xref", "definition", "exhibit"
  anchor_text      TEXT,                        -- the text that triggered the link (optional)
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chunk_links_doc ON chunk_links(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunk_links_src ON chunk_links(src_chunk_id);
CREATE INDEX IF NOT EXISTS idx_chunk_links_dst ON chunk_links(dst_chunk_id);

-- Clause packs: versioned checklists (bank policy packs)
CREATE TABLE IF NOT EXISTS clause_packs (
  pack_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  pack_name        TEXT NOT NULL,
  pack_version     TEXT NOT NULL,
  description      TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(pack_name, pack_version)
);

-- Clauses within a pack
CREATE TABLE IF NOT EXISTS clauses (
  clause_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  pack_id          UUID NOT NULL REFERENCES clause_packs(pack_id) ON DELETE CASCADE,
  clause_key       TEXT NOT NULL,               -- stable ID like "AUDIT_RIGHTS"
  clause_name      TEXT NOT NULL,
  hypothesis       TEXT NOT NULL,               -- for NLI: "This contract grants bank audit rights..."
  severity         risk_level NOT NULL DEFAULT 'MEDIUM',
  required         BOOLEAN NOT NULL DEFAULT true,
  config           JSONB NOT NULL DEFAULT '{}'::jsonb,  -- synonyms, must_haves, thresholds
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(pack_id, clause_key)
);

CREATE INDEX IF NOT EXISTS idx_clauses_pack ON clauses(pack_id);
CREATE INDEX IF NOT EXISTS idx_clauses_key ON clauses(clause_key);

-- Runs: one evaluation execution for a doc using a clause pack
CREATE TABLE IF NOT EXISTS runs (
  run_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  doc_id           UUID NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  pack_id          UUID NOT NULL REFERENCES clause_packs(pack_id),
  status           run_status NOT NULL DEFAULT 'QUEUED',
  started_at       TIMESTAMPTZ,
  completed_at     TIMESTAMPTZ,
  params           JSONB NOT NULL DEFAULT '{}'::jsonb,  -- model versions, thresholds, topk, etc.
  error_message    TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_runs_doc ON runs(doc_id);
CREATE INDEX IF NOT EXISTS idx_runs_pack ON runs(pack_id);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);

-- Clause results: decision + risk per clause
CREATE TABLE IF NOT EXISTS clause_results (
  result_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id           UUID NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
  clause_id        UUID NOT NULL REFERENCES clauses(clause_id),
  decision         clause_decision NOT NULL,
  confidence       DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
  risk             risk_level NOT NULL,
  risk_reasons     JSONB NOT NULL DEFAULT '[]'::jsonb,   -- list of rule IDs / messages
  extracted_fields JSONB NOT NULL DEFAULT '{}'::jsonb,   -- amounts, dates, thresholds
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(run_id, clause_id)
);

CREATE INDEX IF NOT EXISTS idx_clause_results_run ON clause_results(run_id);
CREATE INDEX IF NOT EXISTS idx_clause_results_decision ON clause_results(decision);
CREATE INDEX IF NOT EXISTS idx_clause_results_risk ON clause_results(risk);

-- Evidence spans: exact sentences/snippets supporting each clause result
CREATE TABLE IF NOT EXISTS evidence_spans (
  evidence_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  result_id        UUID NOT NULL REFERENCES clause_results(result_id) ON DELETE CASCADE,
  chunk_id         UUID NOT NULL REFERENCES chunks(chunk_id) ON DELETE CASCADE,
  page_num         INT,
  section_path     TEXT,
  span_text        TEXT NOT NULL,
  char_start       INT,
  char_end         INT,
  score            DOUBLE PRECISION,            -- reranker/sentence score
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evidence_result ON evidence_spans(result_id);
CREATE INDEX IF NOT EXISTS idx_evidence_chunk ON evidence_spans(chunk_id);

-- Audit events (optional but very useful)
CREATE TABLE IF NOT EXISTS audit_events (
  audit_id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  event_type       TEXT NOT NULL,               -- e.g., DOC_UPLOADED, RUN_STARTED, RUN_COMPLETED
  actor            TEXT,                        -- user/service name
  doc_id           UUID REFERENCES documents(doc_id) ON DELETE SET NULL,
  run_id           UUID REFERENCES runs(run_id) ON DELETE SET NULL,
  payload          JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_doc ON audit_events(doc_id);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_events(run_id);
CREATE INDEX IF NOT EXISTS idx_audit_type ON audit_events(event_type);

-- Updated_at trigger helper
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_documents_updated_at ON documents;
CREATE TRIGGER trg_documents_updated_at
BEFORE UPDATE ON documents
FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;
