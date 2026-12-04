"""Regression checks for dispatch assistant boundaries and workflows."""
from io import BytesIO
import json
import os
from datetime import date
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from openpyxl import Workbook

from operations import app as operations_app
import assistant_operations
import dispatcher_ai
from auth import AuthUser, require_dispatcher
from database import connect, initialize
from server import app


class DispatcherAITest(TestCase):
    def test_requires_dispatcher_token(self):
        response = TestClient(app).get("/api/ai/usage")
        self.assertEqual(response.status_code, 401)

    def test_workbook_only_sends_headers_and_calculates_from_values(self):
        book = Workbook()
        book.active.title = "Stops"
        for row in (["Count", "Contact"], [2, "private"], [3, "private"], [None, "skip"]):
            book.active.append(row)
        stream = BytesIO()
        book.save(stream)
        stream.seek(0)
        document = UploadFile(file=stream, filename="sample.xlsx")
        plan = dispatcher_ai.WorkbookQuery(supported=True, sheet="Stops", operation="sum", column="1. Count")
        with patch.object(dispatcher_ai, "structured", return_value=plan) as model:
            result = dispatcher_ai.ask_workbook(document, "Total the Count column")
        self.assertEqual(result["result"], {"value": 5, "numeric_cells": 2, "skipped_cells": 1})
        context = json.loads(model.call_args.args[2])
        self.assertEqual(context["sheets"], {"Stops": ["1. Count", "2. Contact"]})
        self.assertNotIn("private", model.call_args.args[2])

    def test_workbook_rejects_model_selected_column_outside_schema(self):
        plan = dispatcher_ai.WorkbookQuery(supported=True, sheet="Stops", operation="sum", column="Other")
        with self.assertRaises(HTTPException) as failure:
            dispatcher_ai.workbook_result({"Stops": (["1. Count"], [(2,)])}, plan)
        self.assertEqual(failure.exception.status_code, 422)

    def test_approval_rejects_reuse_with_other_route(self):
        connection = Mock()
        context = Mock()
        context.__enter__ = Mock(return_value=connection)
        context.__exit__ = Mock(return_value=False)
        connection.execute.return_value.fetchone.return_value = {
            "route_id": 2, "driver_id": 3, "wave_id": 4, "actor_id": 1
        }
        user = AuthUser(1, "", "dispatcher@example.test", "dispatcher", None, "Dispatch", "", None)
        with patch.object(assistant_operations, "connect", return_value=context):
            with self.assertRaises(HTTPException) as failure:
                assistant_operations.approve_assignment(
                    9, uuid4(), assistant_operations.AssignmentApproval(driver_id=3, wave_id=4), user
                )
        self.assertEqual(failure.exception.status_code, 409)
        self.assertEqual(connection.execute.call_count, 2)


@skipUnless(os.getenv("TEST_DATABASE_URL"), "requires an isolated PostgreSQL database")
class DispatcherAssignmentPostgresTest(TestCase):
    def test_full_wave_rolls_back_and_successful_approval_replays(self):
        with patch.dict(os.environ, {"DATABASE_URL": os.environ["TEST_DATABASE_URL"]}):
            initialize()
            day = date(2035, 2, 1)
            with connect() as db:
                actor_id = db.execute("""
                    INSERT INTO app_users(oidc_subject,email,role,name)
                    VALUES ('test-dispatcher','dispatch@example.test','dispatcher','Dispatch') RETURNING id
                """).fetchone()["id"]
                drivers = [db.execute("INSERT INTO drivers(name) VALUES (%s) RETURNING id", (name,)).fetchone()["id"]
                           for name in ("Driver One", "Driver Two")]
                routes = [db.execute("""
                    INSERT INTO delivery_routes(name,service_date,stops) VALUES (%s,%s,'[]') RETURNING id
                """, (name, day)).fetchone()["id"] for name in ("Route A", "Route B")]
                for driver in drivers:
                    db.execute("""
                        INSERT INTO driver_availability(driver_id,service_date,status,starts_at,ends_at)
                        VALUES (%s,%s,'available','08:00','10:00')
                    """, (driver, day))
                wave = db.execute("""
                    INSERT INTO loading_waves(service_date,zone,starts_at,ends_at,capacity)
                    VALUES (%s,'A','08:00','09:00',1) RETURNING id
                """, (day,)).fetchone()["id"]

            user = AuthUser(actor_id, "", "dispatch@example.test", "dispatcher", None, "Dispatch", "", None)
            operations_app.dependency_overrides[require_dispatcher] = lambda: user
            self.addCleanup(operations_app.dependency_overrides.pop, require_dispatcher)
            client = TestClient(operations_app)
            recommendation = client.get(f"/api/operations/assistant/recommend/{routes[0]}")
            self.assertEqual(recommendation.status_code, 200)
            self.assertEqual(len(recommendation.json()), 2)

            path = f"/api/operations/assistant/approve/{routes[0]}/{uuid4()}"
            payload = {"driver_id": drivers[0], "wave_id": wave}
            for _ in range(2):
                self.assertEqual(client.put(path, json=payload).json(), {"assigned": True})
            conflict = client.put(f"/api/operations/assistant/approve/{routes[1]}/{uuid4()}",
                                  json={"driver_id": drivers[1], "wave_id": wave})
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()["detail"], "The loading wave is full.")
            with connect() as db:
                current = db.execute("SELECT driver_id,status FROM delivery_routes WHERE id=%s",
                                     (routes[1],)).fetchone()
                self.assertEqual(current, {"driver_id": None, "status": "planned"})
                count = db.execute("SELECT count(*) AS total FROM ai_assignment_approvals").fetchone()
                self.assertEqual(count["total"], 1)
