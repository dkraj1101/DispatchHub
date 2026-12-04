"""Import the existing DocuMind SQLite volume into PostgreSQL once."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from database import connect
from psycopg.types.json import Jsonb


TABLES = {
    "documents": "copilot_documents",
    "chunks": "copilot_chunks",
    "loads": "copilot_loads",
    "cases": "copilot_cases",
    "audit": "copilot_audit",
    "metrics": "copilot_metrics",
}


def _rows(source, table):
    cursor = source.execute(f"SELECT * FROM {table}")
    try:
        return [dict(row) for row in cursor]
    finally:
        cursor.close()


def _tables(source):
    cursor = source.execute("SELECT name FROM sqlite_master WHERE type='table'")
    try:
        return {row["name"] for row in cursor}
    finally:
        cursor.close()


def _timestamp(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def migrate(source_path: str) -> dict[str, int]:
    path = Path(source_path)
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        source.row_factory = sqlite3.Row
        tables = _tables(source)
        if not set(TABLES).issubset(tables):
            raise RuntimeError("The legacy DocuMind database is missing required tables.")
        data = {table: _rows(source, table) for table in TABLES}

    counts = {table: len(rows) for table, rows in data.items()}
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(921105)")
        if db.execute("SELECT 1 FROM copilot_migrations WHERE name='sqlite-documind-v1'").fetchone():
            return {}

        for row in data["documents"]:
            db.execute("""INSERT INTO copilot_documents(id,customer,title,version,active)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
                       (row["id"],row["customer"],row["title"],row["version"],bool(row["active"])))
        for row in data["chunks"]:
            db.execute("""INSERT INTO copilot_chunks(id,document_id,page,excerpt,embedding,embedding_model)
                          VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
                       (row["id"],row["document_id"],row["page"],row["excerpt"],row["vector"],row["vector_model"]))
        for row in data["loads"]:
            db.execute("""INSERT INTO copilot_loads(id,customer,appointment) VALUES (%s,%s,%s)
                          ON CONFLICT(id) DO NOTHING""", (row["id"],row["customer"],row["appointment"]))
        for row in data["cases"]:
            db.execute("""INSERT INTO copilot_cases(id,status,data) VALUES (%s,%s,%s)
                          ON CONFLICT(id) DO NOTHING""",
                       (row["id"],row["status"],Jsonb(json.loads(row["data"]))))
        for row in data["audit"]:
            db.execute("""INSERT INTO copilot_audit(id,case_id,event,actor,recorded_at)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
                       (row["id"],row["case_id"],row["event"],row["actor"],_timestamp(row["recorded_at"])))
        for row in data["metrics"]:
            db.execute("""INSERT INTO copilot_metrics(id,operation,mode,elapsed_ms,retrieved_ids,tokens,recorded_at)
                          VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING""",
                       (row["id"],row["operation"],row["mode"],row["elapsed_ms"],
                        Jsonb(json.loads(row["retrieved_ids"])),row["tokens"],_timestamp(row["recorded_at"])))

        for table in ("copilot_documents","copilot_chunks","copilot_cases","copilot_audit","copilot_metrics"):
            db.execute("""SELECT setval(pg_get_serial_sequence(%s,'id')::regclass,
                          GREATEST(COALESCE((SELECT MAX(id) FROM """ + table + """),1),1),
                          EXISTS(SELECT 1 FROM """ + table + """))""", (table,))
        db.execute("INSERT INTO copilot_migrations(name) VALUES ('sqlite-documind-v1')")
    return counts


if __name__ == "__main__":
    source = os.getenv("LEGACY_DOCUMIND_DB", "")
    if source:
        imported = migrate(source)
        if imported:
            print("Imported legacy DocuMind records into PostgreSQL.")
        else:
            print("No legacy DocuMind import was needed.")
