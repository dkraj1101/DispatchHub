"""Availability, loading-wave assignments, and transactional SMS queue."""
import os
import re
from datetime import date, time

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg.errors import UniqueViolation

from auth import AuthUser, require_dispatcher, require_driver
from operations import connect, get_route, router

PHONE = re.compile(r"\+[1-9]\d{7,14}")


def sms_portal():
    return os.getenv("DRIVER_PORTAL_URL", "").strip()


def queue_sms(db, driver, body, purpose):
    url = sms_portal()
    if not url.startswith("https://") or not driver["sms_opt_in"] or not PHONE.fullmatch(driver["phone"]):
        return False
    db.execute("INSERT INTO driver_sms_outbox(driver_id,recipient,body,purpose) VALUES (%s,%s,%s,%s)",
               (driver["id"], driver["phone"], f"DispatchHub: {body} {url}", purpose))
    return True


@router.get("/scheduling")
def schedule(_user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        return {
            "availability": db.execute("""SELECT a.*,d.name FROM driver_availability a JOIN drivers d ON d.id=a.driver_id
                                         ORDER BY a.service_date DESC,a.id DESC LIMIT 200""").fetchall(),
            "waves": db.execute("""SELECT w.*,count(a.route_id) AS assigned FROM loading_waves w
                                  LEFT JOIN loading_wave_assignments a ON a.wave_id=w.id GROUP BY w.id
                                  ORDER BY service_date DESC,starts_at LIMIT 100""").fetchall(),
            "assignments": db.execute("SELECT route_id,driver_id,wave_id FROM loading_wave_assignments").fetchall(),
            "sms": db.execute("""SELECT s.id,s.purpose,s.status,s.error_code,s.updated_at,d.name
                                FROM driver_sms_outbox s JOIN drivers d ON s.driver_id=d.id
                                ORDER BY s.id DESC LIMIT 50""").fetchall(),
        }


class Consent(BaseModel):
    enabled: bool


@router.put("/drivers/{driver_id}/sms-consent")
def consent(driver_id: int, payload: Consent, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        driver = db.execute("SELECT phone,active FROM drivers WHERE id=%s FOR UPDATE", (driver_id,)).fetchone()
        if not driver:
            raise HTTPException(404, "Driver not found.")
        if payload.enabled and (not driver["active"] or not PHONE.fullmatch(driver["phone"])):
            raise HTTPException(400, "Use an active driver with an international phone number, such as +14165550123.")
        db.execute("UPDATE drivers SET sms_opt_in=%s WHERE id=%s", (payload.enabled,driver_id))
    return {"enabled": payload.enabled}


class AvailabilityRequest(BaseModel):
    service_date: date
    driver_ids: list[int] = Field(min_length=1, max_length=100)


@router.post("/availability", status_code=201)
def request_availability(payload: AvailabilityRequest, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        drivers = db.execute("SELECT * FROM drivers WHERE active AND id=ANY(%s) ORDER BY id FOR UPDATE",
                             (sorted(set(payload.driver_ids)),)).fetchall()
        if len(drivers) != len(set(payload.driver_ids)):
            raise HTTPException(400, "Choose active drivers.")
        created = queued = 0
        for driver in drivers:
            result = db.execute("""INSERT INTO driver_availability(driver_id,service_date) VALUES (%s,%s)
                                  ON CONFLICT DO NOTHING RETURNING id""", (driver["id"],payload.service_date)).fetchone()
            if result:
                created += 1
                queued += queue_sms(db, driver, f"Please submit your availability for {payload.service_date.isoformat()} in the Driver Portal.", "availability")
        return {"created": created, "sms_queued": queued}


@router.get("/portal/me/schedule")
def portal_schedule(user: AuthUser = Depends(require_driver)):
    with connect() as db:
        if not db.execute("SELECT id FROM drivers WHERE id=%s AND active", (user.driver_id,)).fetchone():
            raise HTTPException(404, "Active driver not found.")
        return {
            "requests": db.execute("SELECT * FROM driver_availability WHERE driver_id=%s ORDER BY service_date DESC LIMIT 50", (user.driver_id,)).fetchall(),
            "waves": db.execute("""SELECT w.*,r.name AS route_name FROM loading_wave_assignments a
                JOIN loading_waves w ON w.id=a.wave_id JOIN delivery_routes r ON r.id=a.route_id
                WHERE a.driver_id=%s AND r.driver_id=%s ORDER BY w.service_date DESC,w.starts_at""",
                               (user.driver_id,user.driver_id)).fetchall(),
        }


class AvailabilityResponse(BaseModel):
    available: bool
    starts_at: time | None = None
    ends_at: time | None = None


def validate_window(start, end):
    if start is None or end is None or start.tzinfo is not None or end.tzinfo is not None or start >= end:
        raise HTTPException(400, "Enter a start time before the end time, in local depot time.")


@router.put("/portal/me/availability/{request_id}")
def reply_availability(request_id: int, payload: AvailabilityResponse, user: AuthUser = Depends(require_driver)):
    if payload.available:
        validate_window(payload.starts_at,payload.ends_at)
    with connect() as db:
        driver_id = user.driver_id
        active = db.execute("SELECT id FROM drivers WHERE id=%s AND active FOR UPDATE", (driver_id,)).fetchone()
        if not active:
            raise HTTPException(404, "Active driver not found.")
        row = db.execute("SELECT * FROM driver_availability WHERE id=%s AND driver_id=%s FOR UPDATE", (request_id,driver_id)).fetchone()
        if not row:
            raise HTTPException(404, "Availability request not found.")
        waves = db.execute("""SELECT w.starts_at,w.ends_at FROM loading_wave_assignments a
                              JOIN loading_waves w ON w.id=a.wave_id JOIN delivery_routes r ON r.id=a.route_id
                              WHERE a.driver_id=%s AND w.service_date=%s AND r.status IN ('assigned','in_progress')""",
                           (driver_id,row["service_date"])).fetchall()
        if any(not payload.available or payload.starts_at > wave["starts_at"] or payload.ends_at < wave["ends_at"] for wave in waves):
            raise HTTPException(409, "Contact dispatch to change availability for an assigned loading wave.")
        return db.execute("""UPDATE driver_availability SET status=%s,starts_at=%s,ends_at=%s,responded_at=now()
                             WHERE id=%s RETURNING *""",
                          ("available" if payload.available else "unavailable", payload.starts_at if payload.available else None,
                           payload.ends_at if payload.available else None,request_id)).fetchone()


class Wave(BaseModel):
    service_date: date
    zone: str = Field(min_length=1, max_length=50)
    starts_at: time
    ends_at: time
    capacity: int = Field(ge=1,le=100)


@router.post("/waves", status_code=201)
def create_wave(payload: Wave, _user: AuthUser = Depends(require_dispatcher)):
    validate_window(payload.starts_at,payload.ends_at)
    if not payload.zone.strip():
        raise HTTPException(400, "Enter a loading zone.")
    try:
        with connect() as db:
            return db.execute("""INSERT INTO loading_waves(service_date,zone,starts_at,ends_at,capacity)
                                 VALUES (%s,%s,%s,%s,%s) RETURNING *""",
                              (payload.service_date,payload.zone.strip(),payload.starts_at,payload.ends_at,payload.capacity)).fetchone()
    except UniqueViolation as error:
        raise HTTPException(409, "A wave already starts at that zone and time.") from error


@router.put("/waves/{wave_id}")
def update_wave(wave_id: int, payload: Wave, _user: AuthUser = Depends(require_dispatcher)):
    validate_window(payload.starts_at,payload.ends_at)
    if not payload.zone.strip():
        raise HTTPException(400, "Enter a loading zone.")
    try:
        with connect() as db:
            wave = db.execute("SELECT * FROM loading_waves WHERE id=%s FOR UPDATE", (wave_id,)).fetchone()
            if not wave:
                raise HTTPException(404, "Loading wave not found.")

            assigned = db.execute("""SELECT a.route_id,a.driver_id,r.service_date,d.name
                                     FROM loading_wave_assignments a
                                     JOIN delivery_routes r ON r.id=a.route_id
                                     JOIN drivers d ON d.id=a.driver_id
                                     WHERE a.wave_id=%s""", (wave_id,)).fetchall()
            if len(assigned) > payload.capacity:
                raise HTTPException(409, "Capacity cannot be lower than the number of assigned routes.")
            if any(row["service_date"] != payload.service_date for row in assigned):
                raise HTTPException(409, "Move assigned routes to another wave before changing this wave's service date.")

            for assignment in assigned:
                available = db.execute("""SELECT id FROM driver_availability
                                          WHERE driver_id=%s AND service_date=%s AND status='available'
                                          AND starts_at<=%s AND ends_at>=%s""",
                                       (assignment["driver_id"],payload.service_date,payload.starts_at,payload.ends_at)).fetchone()
                if not available:
                    raise HTTPException(409, f"{assignment['name']} is not available for the updated wave window.")

            updated = db.execute("""UPDATE loading_waves
                                    SET service_date=%s,zone=%s,starts_at=%s,ends_at=%s,capacity=%s
                                    WHERE id=%s RETURNING *""",
                                 (payload.service_date,payload.zone.strip(),payload.starts_at,payload.ends_at,payload.capacity,wave_id)).fetchone()

            queued = 0
            drivers = db.execute("""SELECT DISTINCT d.* FROM loading_wave_assignments a
                                    JOIN drivers d ON d.id=a.driver_id
                                    WHERE a.wave_id=%s AND d.active""", (wave_id,)).fetchall()
            for driver in drivers:
                queued += queue_sms(db, driver,
                    f"Loading wave updated for {payload.service_date.isoformat()} at {payload.starts_at.isoformat(timespec='minutes')}–{payload.ends_at.isoformat(timespec='minutes')} depot time in {payload.zone.strip()}. Open the Driver Portal.", "wave")
            return {"wave": updated, "sms_queued": queued}
    except UniqueViolation as error:
        raise HTTPException(409, "A wave already starts at that zone and time.") from error


@router.put("/waves/{wave_id}/routes/{route_id}")
def assign_wave(wave_id: int, route_id: int, _user: AuthUser = Depends(require_dispatcher)):
    with connect() as db:
        initial = get_route(db,route_id)
        driver = db.execute("SELECT * FROM drivers WHERE id=%s AND active FOR UPDATE", (initial["driver_id"],)).fetchone()
        route = get_route(db,route_id,lock=True)
        if not driver or route["status"] != "assigned" or route["driver_id"] != driver["id"]:
            raise HTTPException(409, "Assign an active driver to a route that has not started.")
        return assign_wave_in_transaction(db, route, driver, wave_id)


def assign_wave_in_transaction(db, route, driver, wave_id):
    wave = db.execute("SELECT * FROM loading_waves WHERE id=%s FOR UPDATE", (wave_id,)).fetchone()
    if not wave or wave["service_date"] != route["service_date"]:
        raise HTTPException(409, "Choose a loading wave for the route’s service date.")
    current = db.execute("SELECT wave_id FROM loading_wave_assignments WHERE route_id=%s", (route["id"],)).fetchone()
    if current and current["wave_id"] == wave_id:
        return {"sms_queued": False, "assigned": True}
    available = db.execute("""SELECT id FROM driver_availability WHERE driver_id=%s AND service_date=%s
        AND status='available' AND starts_at<=%s AND ends_at>=%s""",
        (driver["id"],wave["service_date"],wave["starts_at"],wave["ends_at"])).fetchone()
    if not available:
        raise HTTPException(409, "The driver’s submitted availability must cover this wave.")
    count = db.execute("SELECT count(*) AS count FROM loading_wave_assignments WHERE wave_id=%s", (wave_id,)).fetchone()["count"]
    if count >= wave["capacity"]:
        raise HTTPException(409, "The loading wave is full.")
    db.execute("""INSERT INTO loading_wave_assignments(route_id,driver_id,wave_id) VALUES (%s,%s,%s)
                  ON CONFLICT(route_id) DO UPDATE SET driver_id=EXCLUDED.driver_id,wave_id=EXCLUDED.wave_id,assigned_at=now()""",
               (route["id"],driver["id"],wave_id))
    start = wave["starts_at"].isoformat(timespec="minutes")
    return {"assigned": True, "sms_queued": queue_sms(db, driver,
        f"Loading wave update for {wave['service_date'].isoformat()} at {start} depot time. Open the Driver Portal for your zone and route.", "wave")}
