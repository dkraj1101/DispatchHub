"""Copy existing combined PostgreSQL data into service-owned databases, repeat-safely."""
import os

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from database import initialize


OPERATIONS_TABLES = (
    ("drivers", ("id", "name", "phone", "email", "age", "active", "sms_opt_in"), ()),
    ("delivery_routes", ("id", "name", "service_date", "stops", "status", "driver_id", "next_stop"), ("stops",)),
    ("delivery_events", ("id", "route_id", "kind", "details", "created_at"), ("details",)),
    ("dispatch_outbox", ("id", "route_id", "kind", "published_at", "created_at"), ()),
    ("support_messages", ("id", "route_id", "driver_id", "question", "status", "answer", "sources", "mode", "created_at"), ("sources",)),
    ("driver_availability", ("id", "driver_id", "service_date", "status", "starts_at", "ends_at", "responded_at"), ()),
    ("loading_waves", ("id", "service_date", "zone", "starts_at", "ends_at", "capacity"), ()),
    ("loading_wave_assignments", ("route_id", "driver_id", "wave_id", "assigned_at"), ()),
    ("driver_sms_outbox", ("id", "driver_id", "recipient", "body", "purpose", "status", "provider_id", "error_code", "created_at", "updated_at"), ()),
    ("app_users", ("id", "oidc_subject", "email", "role", "driver_id", "name", "phone", "age", "created_at", "updated_at"), ()),
)

DOCUMIND_TABLES = (
    ("driver_policy_chunks", ("id", "document", "page", "passage", "version", "embedding", "embedding_model"), ()),
    ("copilot_documents", ("id", "customer", "title", "version", "active"), ()),
    ("copilot_chunks", ("id", "document_id", "page", "excerpt", "embedding", "embedding_model"), ()),
    ("copilot_loads", ("id", "customer", "appointment"), ()),
    ("copilot_cases", ("id", "status", "data"), ("data",)),
    ("copilot_audit", ("id", "case_id", "event", "actor", "recorded_at"), ()),
    ("copilot_metrics", ("id", "operation", "mode", "elapsed_ms", "retrieved_ids", "tokens", "recorded_at"), ("retrieved_ids",)),
    ("copilot_migrations", ("name", "completed_at"), ()),
)


def source_tables(source):
    rows = source.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema='public' AND table_type='BASE TABLE'"
    ).fetchall()
    return {row["table_name"] for row in rows}


def copy_table(source, target, table, columns, json_columns=()):
    names = sql.SQL(",").join(map(sql.Identifier, columns))
    query = sql.SQL("SELECT {} FROM {}").format(names, sql.Identifier(table))
    rows = source.execute(query).fetchall()
    if not rows:
        return 0
    values = []
    for row in rows:
        values.append(tuple(
            Jsonb(row[column]) if column in json_columns and row[column] is not None
            else row[column]
            for column in columns
        ))
    placeholders = sql.SQL(",").join(
        sql.SQL("{}::vector").format(sql.Placeholder())
        if table == "driver_policy_chunks" and column == "embedding"
        else sql.Placeholder()
        for column in columns
    )
    insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        sql.Identifier(table), names, placeholders
    )
    for row in values:
        target.execute(insert, row)
    return len(rows)


def set_sequence(target, table):
    if not target.execute("SELECT pg_get_serial_sequence(%s,'id') AS seq", (table,)).fetchone()["seq"]:
        return
    statement = sql.SQL("""
        SELECT setval(
            pg_get_serial_sequence({}, 'id')::regclass,
            GREATEST(COALESCE((SELECT MAX(id) FROM {}), 1), 1),
            EXISTS(SELECT 1 FROM {})
        )
    """).format(sql.Literal(table), sql.Identifier(table), sql.Identifier(table))
    target.execute(statement)


def migrate_database(source_url, target_url, target_env, schema_file, tables, marker):
    initialize(schema_file, target_env)
    copied = {}
    with psycopg.connect(source_url, row_factory=psycopg.rows.dict_row) as source:
        source.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        existing = source_tables(source)
        with psycopg.connect(target_url, row_factory=psycopg.rows.dict_row) as target:
            target.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (marker,))
            if target.execute(
                "SELECT 1 FROM service_migrations WHERE name=%s", (marker,)
            ).fetchone():
                return copied
            for table, columns, json_columns in tables:
                if table in existing:
                    copied[table] = copy_table(source, target, table, columns, json_columns)
            for table, columns, _json_columns in tables:
                if "id" in columns:
                    set_sequence(target, table)
            target.execute(
                "INSERT INTO service_migrations(name) VALUES (%s) ON CONFLICT DO NOTHING",
                (marker,),
            )
    return copied


def migrate():
    source_url = os.environ["LEGACY_DATABASE_URL"]
    operations_url = os.environ["OPERATIONS_DATABASE_URL"]
    documind_url = os.environ["DOCUMIND_DATABASE_URL"]

    operations_counts = migrate_database(
        source_url, operations_url, "OPERATIONS_DATABASE_URL", "operations_schema.sql",
        OPERATIONS_TABLES, "combined-dispatch-operations-v1",
    )
    documind_counts = migrate_database(
        source_url, documind_url, "DOCUMIND_DATABASE_URL", "documind_schema.sql",
        DOCUMIND_TABLES, "combined-dispatch-documind-v1",
    )
    print(
        "Service database migration complete: "
        f"{sum(operations_counts.values())} operations rows and "
        f"{sum(documind_counts.values())} DocuMind rows copied."
    )


if __name__ == "__main__":
    migrate()
