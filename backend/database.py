"""Shared PostgreSQL connection and additive schema initialization."""
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=4)


def initialize():
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(921104)")
        db.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))
