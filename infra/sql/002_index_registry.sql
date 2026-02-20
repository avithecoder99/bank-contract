BEGIN;

CREATE TABLE IF NOT EXISTS document_indexes (
  doc_index_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  doc_id            UUID NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
  embedding_model   TEXT NOT NULL,
  faiss_index_uri   TEXT NOT NULL,
  id_map_uri        TEXT NOT NULL,
  os_index_name     TEXT NOT NULL,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (doc_id, embedding_model, os_index_name)
);

CREATE INDEX IF NOT EXISTS idx_doc_indexes_doc ON document_indexes(doc_id);

COMMIT;
