"""Shared PostgreSQL connection and additive schema initialization."""
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect(url_env="DATABASE_URL"):
    return psycopg.connect(os.environ[url_env], row_factory=dict_row, connect_timeout=4)


def initialize(schema_file="operations_schema.sql", url_env="DATABASE_URL"):
    with connect(url_env) as db:
        db.execute("SELECT pg_advisory_xact_lock(921104)")
        schema_path = Path(__file__).with_name(schema_file)
        if not schema_path.is_file():
            raise RuntimeError(f"Database schema file not found: {schema_file}")
        db.execute(schema_path.read_text(encoding="utf-8"))
