"""Provision databases on the dedicated DispatchHub PostgreSQL instance."""
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo


DATABASES = (
    ("dispatch_operations", "dispatch_operations_app", "OPERATIONS_DB_PASSWORD"),
    ("dispatch_documind", "dispatch_documind_app", "DOCUMIND_DB_PASSWORD"),
    ("dispatch_worker", "dispatch_worker_app", "WORKER_DB_PASSWORD"),
    ("dispatch_keycloak", "dispatch_keycloak_app", "KEYCLOAK_DB_PASSWORD"),
)


def bootstrap():
    admin_url = os.environ["DATABASE_ADMIN_URL"]
    with psycopg.connect(admin_url, autocommit=True) as admin:
        for database_name, role_name, password_name in DATABASES:
            password = os.environ[password_name]
            role_exists = admin.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (role_name,)
            ).fetchone()
            if role_exists:
                admin.execute(
                    sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(role_name), sql.Literal(password)
                    )
                )
            else:
                admin.execute(
                    sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(role_name), sql.Literal(password)
                    )
                )

            database_exists = admin.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (database_name,)
            ).fetchone()
            if not database_exists:
                admin.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(database_name), sql.Identifier(role_name)
                    )
                )
            else:
                admin.execute(
                    sql.SQL("ALTER DATABASE {} OWNER TO {}").format(
                        sql.Identifier(database_name), sql.Identifier(role_name)
                    )
                )

            admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
                    sql.Identifier(database_name)
            ))

        # CONNECT is inherited from PUBLIC by default, even by newly created roles.
        for database_name in ("dispatch", "postgres", "template1"):
            admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(
                    sql.Identifier(database_name)
            ))

    documind_admin_url = make_conninfo(
        admin_url, dbname="dispatch_documind"
    )
    with psycopg.connect(documind_admin_url, autocommit=True) as documind:
        documind.execute("CREATE EXTENSION IF NOT EXISTS vector")


if __name__ == "__main__":
    bootstrap()
    print("Service databases and roles are ready.")
