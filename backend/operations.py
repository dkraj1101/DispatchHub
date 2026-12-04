"""PostgreSQL-backed dispatch operations and driver support API."""
import os
from contextlib import asynccontextmanager
from datetime import date
import re
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator
from redis import Redis
from redis.exceptions import RedisError

from auth import AuthUser, router as auth_router, require_dispatcher, require_driver
from database import connect, initialize
from service_auth import require_internal_service

router = APIRouter(prefix="/api/operations")


def cache():
    return Redis.from_url(os.environ["REDIS_URL"], decode_responses=True, socket_timeout=1, socket_connect_timeout=1)


def get_route(db, route_id, lock=False):
    query = "SELECT * FROM delivery_routes WHERE id=%s"
    if lock:
        query += " FOR UPDATE"
    row = db.execute(query, (route_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Route not found.")
    return row


def write_event(db, route_id, kind, details):
    event_id = uuid4()
    db.execute("INSERT INTO delivery_events(id,route_id,kind,details) VALUES (%s,%s,%s,%s)", (event_id, route_id, kind, Jsonb(details)))
    db.execute("INSERT INTO dispatch_outbox(id,route_id,kind) VALUES (%s,%s,%s)", (event_id, route_id, kind))
    return event_id


@router.get("/health")
def health():
    try:
        with connect() as db:
            db.execute("SELECT 1")
    except psycopg.Error as error:
        raise HTTPException(503, "Database unavailable.") from error
    return {"status": "ready"}


@router.post("/internal/outbox/claim")
def claim_outbox(_service=Depends(require_internal_service)):
    lease_token = uuid4()
    with connect() as db:
        row = db.execute("""
            WITH candidate AS (
                SELECT id FROM dispatch_outbox
                WHERE published_at IS NULL
                  AND (lease_until IS NULL OR lease_until < now())
                ORDER BY created_at,id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE dispatch_outbox AS outbox
            SET lease_token=%s,lease_until=now()+interval '30 seconds',attempts=attempts+1
            FROM candidate
            WHERE outbox.id=candidate.id
            RETURNING outbox.id,outbox.route_id,outbox.kind,outbox.created_at,
                      outbox.lease_token
        """, (lease_token,)).fetchone()
    return dict(row) if row else None


class OutboxLease(BaseModel):
    lease_token: UUID


@router.post("/internal/outbox/{event_id}/published")
def mark_outbox_published(event_id: UUID, payload: OutboxLease,
                          _service=Depends(require_internal_service)):
    with connect() as db:
        row = db.execute("""UPDATE dispatch_outbox
                            SET published_at=now(),lease_token=NULL,lease_until=NULL
                            WHERE id=%s AND lease_token=%s AND published_at IS NULL
                            RETURNING id""", (event_id,payload.lease_token)).fetchone()
    if not row:
        raise HTTPException(409, "The outbox lease expired or was already completed.")
    return {"published": True}


@router.post("/internal/outbox/{event_id}/release")
def release_outbox_lease(event_id: UUID, payload: OutboxLease,
                         _service=Depends(require_internal_service)):
    with connect() as db:
        db.execute("""UPDATE dispatch_outbox
                      SET lease_token=NULL,lease_until=NULL
                      WHERE id=%s AND lease_token=%s AND published_at IS NULL""",
                   (event_id,payload.lease_token))
    return {"released": True}


@router.get("/internal/support/{message_id}")
def support_context(message_id: UUID, _service=Depends(require_internal_service)):
    with connect() as db:
        row = db.execute("""SELECT id,question,status FROM support_messages WHERE id=%s""",
                         (message_id,)).fetchone()
    return dict(row) if row else None


class SupportResult(BaseModel):
    status: str = Field(pattern="^(answered|escalated)$")
    answer: str = Field(min_length=1, max_length=4000)
    sources: list[dict] = Field(default_factory=list)
    mode: str = Field(pattern="^(policy|ai|escalation)$")


@router.post("/internal/support/{message_id}/result")
def save_support_result(message_id: UUID, payload: SupportResult,
                        _service=Depends(require_internal_service)):
    with connect() as db:
        row = db.execute("""UPDATE support_messages
                            SET status=%s,answer=%s,sources=%s,mode=%s
                            WHERE id=%s AND status='queued'
                            RETURNING id""",
                         (payload.status,payload.answer,Jsonb(payload.sources),
                          payload.mode,message_id)).fetchone()
    return {"updated": row is not None}


@router.post("/internal/sms/claim")
def claim_sms(_service=Depends(require_internal_service)):
    with connect() as db:
        db.execute("""UPDATE driver_sms_outbox
                      SET status='unknown',error_code='send_interrupted',updated_at=now()
                      WHERE status='sending' AND updated_at < now() - interval '5 minutes'""")
        item = db.execute("""SELECT s.id,s.recipient,s.body,s.driver_id,
                                    d.active,d.sms_opt_in,d.phone
                             FROM driver_sms_outbox s
                             JOIN drivers d ON d.id=s.driver_id
                             WHERE s.status='queued'
                             ORDER BY s.id
                             LIMIT 1
                             FOR UPDATE OF s SKIP LOCKED""").fetchone()
        if not item:
            return None
        if (not item["active"] or not item["sms_opt_in"]
                or item["phone"] != item["recipient"]):
            db.execute("""UPDATE driver_sms_outbox
                          SET status='failed',error_code='recipient_or_consent_changed',updated_at=now()
                          WHERE id=%s AND status='queued'""", (item["id"],))
            return None
        return db.execute("""UPDATE driver_sms_outbox
                             SET status='sending',updated_at=now()
                             WHERE id=%s AND status='queued'
                             RETURNING id,recipient,body""", (item["id"],)).fetchone()


class SmsResult(BaseModel):
    status: str = Field(pattern="^(submitted|failed|unknown)$")
    provider_id: str | None = None
    error_code: str | None = None


@router.post("/internal/sms/{sms_id}/result")
def save_sms_result(sms_id: int, payload: SmsResult,
                    _service=Depends(require_internal_service)):
    with connect() as db:
        row = db.execute("""UPDATE driver_sms_outbox
                            SET status=%s,provider_id=%s,error_code=%s,updated_at=now()
                            WHERE id=%s AND status='sending'
                            RETURNING id""",
                         (payload.status,payload.provider_id,payload.error_code,sms_id)).fetchone()
    return {"updated": row is not None}


class DriverForm(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    phone: str = Field(default="", max_length=40)
    email: str = Field(min_length=3, max_length=254)
    age: int | None = Field(default=None, ge=0, le=130)
    active: bool = True

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        if not value.strip():
            raise ValueError("Enter a driver name.")
        return value.strip()

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value):
        normalized = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized):
            raise ValueError("Enter a valid email address for driver sign-in.")
        return normalized


@router.get("/drivers")
def drivers(_user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("SELECT * FROM drivers ORDER BY id").fetchall()


@router.post("/drivers", status_code=201)
def create_driver(payload: DriverForm, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        try:
            return db.execute("""INSERT INTO drivers(name,phone,email,age,active)
                                 VALUES (%s,%s,%s,%s,%s) RETURNING *""",
                              (payload.name,payload.phone,payload.email,payload.age,payload.active)).fetchone()
        except UniqueViolation as error:
            raise HTTPException(409, "A driver with this email already exists.") from error


@router.put("/drivers/{driver_id}")
def update_driver(driver_id: int, payload: DriverForm, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        current = db.execute("SELECT id FROM drivers WHERE id=%s FOR UPDATE", (driver_id,)).fetchone()
        if not current:
            raise HTTPException(404, "Driver not found.")
        if not payload.active and db.execute("SELECT 1 FROM delivery_routes WHERE driver_id=%s AND status IN ('assigned','in_progress')", (driver_id,)).fetchone():
            raise HTTPException(409, "Finish or reassign this driver's active routes before deactivation.")
        try:
            updated = db.execute("""UPDATE drivers SET name=%s,phone=%s,email=%s,age=%s,active=%s
                                    WHERE id=%s RETURNING *""",
                                 (payload.name,payload.phone,payload.email,payload.age,payload.active,driver_id)).fetchone()
            db.execute("""UPDATE app_users SET email=%s,name=%s,phone=%s,age=%s,updated_at=now()
                          WHERE driver_id=%s""",
                       (payload.email,payload.name,payload.phone,payload.age,driver_id))
            return updated
        except UniqueViolation as error:
            raise HTTPException(409, "A driver with this email already exists.") from error


@router.get("/drivers/{driver_id}/inspection")
def inspect_driver(driver_id: int, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        driver = db.execute("SELECT id,name,email,phone,age,active,sms_opt_in FROM drivers WHERE id=%s",
                            (driver_id,)).fetchone()
        if not driver:
            raise HTTPException(404, "Driver not found.")
        return {
            "driver": driver,
            "routes": db.execute("""SELECT * FROM delivery_routes
                                    WHERE driver_id=%s ORDER BY service_date DESC,id DESC""",
                                 (driver_id,)).fetchall(),
            "availability": db.execute("""SELECT * FROM driver_availability
                                          WHERE driver_id=%s ORDER BY service_date DESC LIMIT 50""",
                                       (driver_id,)).fetchall(),
            "waves": db.execute("""SELECT w.*,r.name AS route_name FROM loading_wave_assignments a
                                   JOIN loading_waves w ON w.id=a.wave_id
                                   JOIN delivery_routes r ON r.id=a.route_id
                                   WHERE a.driver_id=%s AND r.driver_id=%s
                                   ORDER BY w.service_date DESC,w.starts_at""",
                                (driver_id,driver_id)).fetchall(),
            "messages": db.execute("""SELECT s.id,s.question,s.answer,s.status,s.created_at,r.name AS route_name
                                      FROM support_messages s JOIN delivery_routes r ON r.id=s.route_id
                                      WHERE s.driver_id=%s ORDER BY s.created_at DESC LIMIT 50""",
                                   (driver_id,)).fetchall(),
        }


class Stop(BaseModel):
    address: str = Field(min_length=1, max_length=240)
    package: str = Field(min_length=1, max_length=64)

    @field_validator("address", "package")
    @classmethod
    def normalize(cls, value):
        if not value.strip():
            raise ValueError("Stop fields cannot be blank.")
        return value.strip()


class RouteForm(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    service_date: date
    stops: list[Stop] = Field(min_length=1, max_length=50)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value):
        if not value.strip():
            raise ValueError("Enter a route name.")
        return value.strip()


@router.get("/routes")
def routes(_user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("""
          SELECT r.*,d.name driver_name FROM delivery_routes r LEFT JOIN drivers d ON d.id=r.driver_id
          ORDER BY r.service_date DESC,r.id DESC
        """).fetchall()


@router.post("/routes", status_code=201)
def create_route(payload: RouteForm, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("INSERT INTO delivery_routes(name,service_date,stops) VALUES (%s,%s,%s) RETURNING *",
                          (payload.name, payload.service_date, Jsonb([stop.model_dump() for stop in payload.stops]))).fetchone()


@router.put("/routes/{route_id}")
def edit_route(route_id: int, payload: RouteForm, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        route = get_route(db, route_id, lock=True)
        if route["status"] != "planned":
            raise HTTPException(409, "Unassign a planned route before editing its stops or date.")
        return db.execute("UPDATE delivery_routes SET name=%s,service_date=%s,stops=%s WHERE id=%s RETURNING *",
                          (payload.name, payload.service_date, Jsonb([stop.model_dump() for stop in payload.stops]), route_id)).fetchone()


class Assignment(BaseModel):
    driver_id: int | None = Field(default=None, ge=1)


@router.put("/routes/{route_id}/assignment")
def assign(route_id: int, payload: Assignment, _user: AuthUser = Depends(require_dispatcher)):
    try:
        with connect() as db:
            if payload.driver_id is not None:
                driver = db.execute("SELECT active FROM drivers WHERE id=%s FOR UPDATE", (payload.driver_id,)).fetchone()
                if not driver or not driver["active"]:
                    raise HTTPException(409, "Choose an active driver.")
            route = get_route(db, route_id, lock=True)
            if route["status"] not in ("planned", "assigned"):
                raise HTTPException(409, "An in-progress or completed route cannot be reassigned.")
            if route["driver_id"] == payload.driver_id:
                return route
            db.execute("DELETE FROM loading_wave_assignments WHERE route_id=%s", (route_id,))
            status = "assigned" if payload.driver_id else "planned"
            changed = db.execute("UPDATE delivery_routes SET driver_id=%s,status=%s WHERE id=%s RETURNING *",
                                 (payload.driver_id, status, route_id)).fetchone()
            write_event(db, route_id, "route.assignment_changed", {"driver_id": payload.driver_id})
            return changed
    except UniqueViolation as error:
        raise HTTPException(409, "This driver already has an active route on that service date.") from error


@router.get("/portal/me/routes")
def driver_routes(user: AuthUser = Depends(require_driver)):
    with connect() as db:
        return db.execute("""SELECT r.* FROM delivery_routes r JOIN drivers d ON r.driver_id=d.id
                             WHERE r.driver_id=%s AND d.active ORDER BY r.service_date DESC,r.id DESC""", (user.driver_id,)).fetchall()


def assigned_route(db, driver_id, route_id, lock=False):
    route = get_route(db, route_id, lock)
    if route["driver_id"] != driver_id:
        raise HTTPException(404, "Route not assigned to this driver.")
    return route


class Progress(BaseModel):
    action: str = Field(pattern="^(start|deliver|attempt)$")
    stop: int | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=500)


@router.post("/portal/me/routes/{route_id}/progress")
def progress(route_id: int, payload: Progress, user: AuthUser = Depends(require_driver)):
    with connect() as db:
        route = assigned_route(db, user.driver_id, route_id, lock=True)
        next_stop = route["next_stop"]
        if payload.action == "start" and route["status"] == "assigned":
            status = "in_progress"
        elif payload.action in ("deliver", "attempt") and route["status"] == "in_progress" and payload.stop == next_stop:
            if payload.action == "attempt" and not payload.note.strip():
                raise HTTPException(400, "Enter a reason for the unsuccessful attempt.")
            next_stop += 1
            status = "completed" if next_stop == len(route["stops"]) else "in_progress"
        else:
            raise HTTPException(409, "This action does not match the current route or stop.")
        write_event(db, route_id, "route." + payload.action, {"stop": payload.stop, "note": payload.note})
        return db.execute("UPDATE delivery_routes SET status=%s,next_stop=%s WHERE id=%s RETURNING *",
                          (status, next_stop, route_id)).fetchone()


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@router.post("/portal/me/routes/{route_id}/chat", status_code=202)
def ask(route_id: int, payload: Question, user: AuthUser = Depends(require_driver)):
    driver_id = user.driver_id
    question = payload.question.strip()
    if not question:
        raise HTTPException(400, "Enter a question.")
    try:
        with cache() as redis:
            key = f"driver-chat:{driver_id}"
            with redis.pipeline(transaction=True) as pipe:
                count, _ = pipe.incr(key).expire(key, 60, nx=True).execute()
            if count > 12:
                raise HTTPException(429, "Too many requests. Try again in a minute.")
    except RedisError:
        pass
    with connect() as db:
        assigned_route(db, driver_id, route_id, lock=True)
        event_id = write_event(db, route_id, "driver.support_requested", {"driver_id": driver_id})
        db.execute("INSERT INTO support_messages(id,route_id,driver_id,question) VALUES (%s,%s,%s,%s)",
                   (event_id, route_id, driver_id, question))
    return {"id": event_id, "status": "queued"}


@router.get("/portal/me/routes/{route_id}/chat")
def history(route_id: int, user: AuthUser = Depends(require_driver)):
    with connect() as db:
        assigned_route(db, user.driver_id, route_id)
        return db.execute("SELECT * FROM support_messages WHERE route_id=%s AND driver_id=%s ORDER BY created_at,id", (route_id,user.driver_id)).fetchall()


@router.get("/support")
def support(_user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("""SELECT s.*,d.name driver_name,r.name route_name FROM support_messages s
                             JOIN drivers d ON s.driver_id=d.id JOIN delivery_routes r ON r.id=s.route_id
                             ORDER BY s.created_at DESC LIMIT 100""").fetchall()


@router.put("/support/{message_id}")
def resolve(message_id: UUID, payload: Question, user: AuthUser = Depends(require_dispatcher)):
    answer = payload.question.strip()
    if not answer:
        raise HTTPException(400, "Enter a reply.")
    with connect() as db:
        updated = db.execute("UPDATE support_messages SET answer=%s,status='resolved',mode='dispatcher',sources='[]' WHERE id=%s AND status IN ('queued','escalated') RETURNING *",
                             (answer,message_id)).fetchone()
        if not updated:
            raise HTTPException(409, "Only queued or escalated requests can be resolved.")
        write_event(db, updated["route_id"], "driver.support_resolved", {"message_id": str(message_id), "actor": user.email})
        return updated


@asynccontextmanager
async def lifespan(_app):
    initialize()
    yield


app = FastAPI(title="DispatchHub Operations", lifespan=lifespan)
import scheduling  # Register routes on the shared operations router.

import assistant_operations  # Register dispatcher AI operations.

app.include_router(router)
app.include_router(auth_router)

