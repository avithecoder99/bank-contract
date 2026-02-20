BEGIN;

-- Per-request API telemetry (latency, status, path)
CREATE TABLE IF NOT EXISTS api_request_metrics (
  id          BIGSERIAL PRIMARY KEY,
  ts          TIMESTAMPTZ NOT NULL DEFAULT now(),
  method      TEXT NOT NULL,
  path        TEXT NOT NULL,
  status_code INT  NOT NULL,
  latency_ms  INT  NOT NULL,
  client_ip   TEXT NULL
);

CREATE INDEX IF NOT EXISTS idx_api_request_metrics_ts ON api_request_metrics(ts);
CREATE INDEX IF NOT EXISTS idx_api_request_metrics_path_ts ON api_request_metrics(path, ts);
CREATE INDEX IF NOT EXISTS idx_api_request_metrics_status_ts ON api_request_metrics(status_code, ts);

-- Per-run analytics (business & retrieval proxies)
CREATE TABLE IF NOT EXISTS run_metrics (
  run_id              UUID PRIMARY KEY,
  ts                  TIMESTAMPTZ NOT NULL DEFAULT now(),
  doc_id              UUID NOT NULL,
  pack_name           TEXT NOT NULL,
  pack_version        TEXT NOT NULL,
  total_clauses       INT  NOT NULL,
  required_failed     INT  NOT NULL,
  high_not_present    INT  NOT NULL,
  ambiguity_rate      DOUBLE PRECISION NOT NULL,
  evidence_coverage   DOUBLE PRECISION NOT NULL,
  avg_top1_score      DOUBLE PRECISION NULL,
  avg_confidence      DOUBLE PRECISION NOT NULL,
  decisions           JSONB NOT NULL,
  risks               JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_run_metrics_ts ON run_metrics(ts);
CREATE INDEX IF NOT EXISTS idx_run_metrics_pack_ts ON run_metrics(pack_name, pack_version, ts);

COMMIT;
