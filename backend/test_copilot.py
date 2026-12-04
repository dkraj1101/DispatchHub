import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile

from copilot import Approval, Intake, Query, approve, create_case, get_case, initialize_demo_data, query, upload
from database import initialize
from migrate_documind import migrate


class FakeConnection:
    def __init__(self):
        self.statements = []
        self.migration_complete = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, query, params=()):
        self.statements.append((query, params))
        if query.startswith("SELECT 1 FROM copilot_migrations"):
            return FakeResult({"name": "sqlite-documind-v1"} if self.migration_complete else None)
        if query.startswith("INSERT INTO copilot_migrations"):
            self.migration_complete = True
        return FakeResult(None)


class FakeResult:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class DocuMindMigrationTest(unittest.TestCase):
    def create_legacy_db(self, path):
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE documents(id INTEGER,customer TEXT,title TEXT,version INTEGER,active INTEGER);
                CREATE TABLE chunks(id INTEGER,document_id INTEGER,page INTEGER,excerpt TEXT,vector TEXT,vector_model TEXT);
                CREATE TABLE loads(id TEXT,customer TEXT,appointment TEXT);
                CREATE TABLE cases(id INTEGER,status TEXT,data TEXT);
                CREATE TABLE audit(id INTEGER,case_id INTEGER,event TEXT,actor TEXT,recorded_at TEXT);
                CREATE TABLE metrics(id INTEGER,operation TEXT,mode TEXT,elapsed_ms INTEGER,retrieved_ids TEXT,tokens INTEGER,recorded_at TEXT);
                INSERT INTO documents VALUES (1,'northstar','Policy',2,1);
                INSERT INTO chunks VALUES (3,1,1,'Late deliveries notify the customer.',NULL,NULL);
                INSERT INTO loads VALUES ('DH-104','northstar','2:00 p.m.');
                INSERT INTO cases VALUES (2,'Approved','{"message":"Delay reported"}');
                INSERT INTO audit VALUES (5,2,'Case approved','Dispatcher','2025-01-01T12:00:00+00:00');
                INSERT INTO metrics VALUES (7,'query','keyword',12,'[3]',NULL,'2025-01-01T12:00:00+00:00');
            """)

    def test_import_copies_records_once(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "legacy.sqlite3"
        self.create_legacy_db(path)
        connection = FakeConnection()

        with patch("migrate_documind.connect", return_value=connection):
            counts = migrate(str(path))
            second_import = migrate(str(path))

        self.assertEqual(counts, {
            "documents": 1, "chunks": 1, "loads": 1,
            "cases": 1, "audit": 1, "metrics": 1,
        })
        self.assertEqual(second_import, {})
        inserted = [(query, params) for query, params in connection.statements
                    if query.startswith("INSERT INTO copilot_")]
        self.assertEqual(sum(query.startswith("INSERT INTO copilot_documents") for query, _ in inserted), 1)
        case_params = next(params for query, params in inserted if query.startswith("INSERT INTO copilot_cases"))
        self.assertEqual(case_params[2].obj, {"message": "Delay reported"})
        metric_params = next(params for query, params in inserted if query.startswith("INSERT INTO copilot_metrics"))
        self.assertEqual(metric_params[4].obj, [3])

    def test_missing_legacy_database_is_a_noop(self):
        self.assertEqual(migrate("missing-documind.sqlite3"), {})

    def test_incomplete_legacy_database_is_rejected(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "incomplete.sqlite3"
        sqlite3.connect(path).close()
        with self.assertRaisesRegex(RuntimeError, "missing required tables"):
            migrate(str(path))


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "set TEST_DATABASE_URL to an isolated PostgreSQL database")
class DocuMindPostgresTest(unittest.TestCase):
    def setUp(self):
        self.database_env = patch.dict(os.environ, {
            "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
            "OPENAI_API_KEY": "",
        })
        self.database_env.start()
        initialize("documind_schema.sql")
        initialize_demo_data()

    def tearDown(self):
        self.database_env.stop()

    def test_keyword_query_returns_active_policy_source(self):
        result = query(Query(customer="northstar", question="When should dispatch notify a customer?"))
        self.assertTrue(result["sources"])
        self.assertEqual(result["sources"][0]["title"], "Late arrival policy")

    def test_late_load_can_be_reviewed_and_approved(self):
        case = create_case(Intake(message="DH-104 is running 90 minutes late."))
        self.assertEqual(case["status"], "Ready for review")
        approve(case["id"], Approval(draft="Reviewed customer update", reviewer="Test reviewer"))
        saved = get_case(case["id"])
        self.assertEqual(saved["status"], "Approved")
        self.assertEqual(saved["approved_draft"], "Reviewed customer update")
        self.assertEqual(saved["audit"][-1]["actor"], "Test reviewer")

    def test_upload_activates_a_new_policy_version(self):
        file = UploadFile(file=io.BytesIO(b"Notify the customer if a delay exceeds 45 minutes."),
                          filename="policy.txt")
        uploaded = upload("northstar", "Late arrival policy", file)
        case = create_case(Intake(message="DH-104 is running 50 minutes late."))
        self.assertEqual(case["status"], "Ready for review")
        self.assertEqual(case["threshold_minutes"], 45)
        self.assertEqual(case["sources"][0]["version"], uploaded["version"])


if __name__ == "__main__":
    unittest.main()
