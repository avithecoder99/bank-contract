import os
import yaml
import psycopg2
from psycopg2.extras import Json


def get_conn():
    return psycopg2.connect(
        host=os.getenv("PGHOST", "127.0.0.1"),
        port=int(os.getenv("PGPORT", "5433")),
        dbname=os.getenv("PGDATABASE", "contracts_db"),
        user=os.getenv("PGUSER", "demo_user"),
        password=os.getenv("PGPASSWORD", "demo_pass"),
    )


def load_yaml(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def upsert_pack_and_clauses(conn, payload: dict):
    pack = payload["pack"]
    clauses = payload["clauses"]

    with conn.cursor() as cur:
        # Upsert clause pack
        cur.execute(
            """
            INSERT INTO clause_packs (pack_name, pack_version, description)
            VALUES (%s, %s, %s)
            ON CONFLICT (pack_name, pack_version)
            DO UPDATE SET description = EXCLUDED.description
            RETURNING pack_id;
            """,
            (pack["name"], pack["version"], pack.get("description")),
        )
        pack_id = cur.fetchone()[0]

        # Upsert clauses
        for c in clauses:
            cur.execute(
                """
                INSERT INTO clauses
                  (pack_id, clause_key, clause_name, hypothesis, severity, required, config)
                VALUES
                  (%s, %s, %s, %s, %s::risk_level, %s, %s::jsonb)
                ON CONFLICT (pack_id, clause_key)
                DO UPDATE SET
                  clause_name = EXCLUDED.clause_name,
                  hypothesis  = EXCLUDED.hypothesis,
                  severity    = EXCLUDED.severity,
                  required    = EXCLUDED.required,
                  config      = EXCLUDED.config
                RETURNING clause_id;
                """,
                (
                    pack_id,
                    c["key"],
                    c["name"],
                    c["hypothesis"],
                    c.get("severity", "MEDIUM"),
                    bool(c.get("required", True)),
                    Json(c.get("config", {})),
                ),
            )
            _ = cur.fetchone()[0]

    conn.commit()
    return pack_id


def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--path", required=True, help="Path to clause pack YAML")
    args = parser.parse_args()

    payload = load_yaml(args.path)

    conn = get_conn()
    try:
        pack_id = upsert_pack_and_clauses(conn, payload)
        print(f"[OK] Loaded clause pack into DB. pack_id={pack_id}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
