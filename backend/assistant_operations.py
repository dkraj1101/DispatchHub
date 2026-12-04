"""Dispatcher AI read models and the transactional approval boundary."""
from datetime import date

from fastapi import Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, Field
from uuid import UUID

from auth import AuthUser, require_dispatcher
from operations import connect, get_route, router, write_event
from scheduling import assign_wave_in_transaction


class DriverSearch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(max_length=100)
    active: bool | None
    available_on: date | None


@router.post("/assistant/drivers")
def search_drivers(filters: DriverSearch, _user=Depends(require_dispatcher)):
    with connect() as db:
        return db.execute("""
            SELECT d.id,d.name,d.active FROM drivers d
            WHERE (%s::text IS NULL OR strpos(lower(d.name), lower(%s)) > 0)
              AND (%s::boolean IS NULL OR d.active = %s)
              AND (%s::date IS NULL OR EXISTS (
                SELECT 1 FROM driver_availability a WHERE a.driver_id=d.id
                  AND a.service_date=%s AND a.status='available'
              ))
            ORDER BY d.name,d.id LIMIT 30
        """, (filters.name, filters.name, filters.active, filters.active,
              filters.available_on, filters.available_on)).fetchall()


@router.get("/assistant/report/{service_date}")
def report(service_date: date, _user=Depends(require_dispatcher)):
    with connect() as db:
        return {
            "service_date": service_date,
            "routes": db.execute("""
                SELECT status,count(*) AS total FROM delivery_routes
                WHERE service_date=%s GROUP BY status ORDER BY status
            """, (service_date,)).fetchall(),
            "waves": db.execute("""
                SELECT w.zone,w.starts_at,w.capacity,count(a.route_id) AS allocated
                FROM loading_waves w LEFT JOIN loading_wave_assignments a ON a.wave_id=w.id
                WHERE w.service_date=%s GROUP BY w.id ORDER BY w.starts_at,w.id LIMIT 100
            """, (service_date,)).fetchall(),
        }


@router.get("/assistant/recommend/{route_id}")
def recommend(route_id: int, _user=Depends(require_dispatcher)):
    with connect() as db:
        route = get_route(db, route_id)
        if route["status"] != "planned":
            raise HTTPException(409, "Choose a planned route without a driver.")
        return db.execute("""
            SELECT d.id AS driver_id,d.name,w.id AS wave_id,w.zone,w.starts_at
            FROM loading_waves w
            JOIN driver_availability a ON a.service_date=w.service_date AND a.status='available'
                AND a.starts_at<=w.starts_at AND a.ends_at>=w.ends_at
            JOIN drivers d ON d.id=a.driver_id AND d.active
            WHERE w.service_date=%s
              AND (SELECT count(*) FROM loading_wave_assignments x WHERE x.wave_id=w.id)<w.capacity
              AND NOT EXISTS (SELECT 1 FROM delivery_routes r WHERE r.driver_id=d.id
                  AND r.service_date=w.service_date AND r.status IN ('assigned','in_progress'))
            ORDER BY w.starts_at,w.id,d.id LIMIT 10
        """, (route["service_date"],)).fetchall()


class AssignmentApproval(BaseModel):
    driver_id: int = Field(gt=0)
    wave_id: int = Field(gt=0)


@router.put("/assistant/approve/{route_id}/{approval_id}")
def approve_assignment(route_id: int, approval_id: UUID, payload: AssignmentApproval,
                       user: AuthUser = Depends(require_dispatcher)):
    try:
        with connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(approval_id),))
            receipt = db.execute("""
                SELECT route_id,driver_id,wave_id,actor_id FROM ai_assignment_approvals WHERE id=%s
            """, (approval_id,)).fetchone()
            expected = {"route_id": route_id, "driver_id": payload.driver_id,
                        "wave_id": payload.wave_id, "actor_id": user.id}
            if receipt:
                if receipt != expected:
                    raise HTTPException(409, "This approval ID has already been used.")
                return {"assigned": True}
            driver = db.execute("SELECT * FROM drivers WHERE id=%s AND active FOR UPDATE",
                                (payload.driver_id,)).fetchone()
            if not driver:
                raise HTTPException(409, "The proposed driver is no longer active.")
            route = get_route(db, route_id, lock=True)
            if route["status"] != "planned" or route["driver_id"] is not None:
                raise HTTPException(409, "The proposed route is no longer unassigned.")
            changed = db.execute("""
                UPDATE delivery_routes SET driver_id=%s,status='assigned' WHERE id=%s RETURNING *
            """, (driver["id"], route_id)).fetchone()
            assign_wave_in_transaction(db, changed, driver, payload.wave_id)
            db.execute("""
                INSERT INTO ai_assignment_approvals(id,route_id,driver_id,wave_id,actor_id)
                VALUES (%s,%s,%s,%s,%s)
            """, (approval_id, route_id, driver["id"], payload.wave_id, user.id))
            write_event(db, route_id, "route.assignment_changed",
                        {"driver_id": driver["id"], "wave_id": payload.wave_id,
                         "approval_id": str(approval_id), "actor_id": user.id})
            return {"assigned": True}
    except UniqueViolation as error:
        raise HTTPException(409, "The driver already has an active route that day.") from error
