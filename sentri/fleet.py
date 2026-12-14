from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta
from hashlib import sha256
import json
import secrets

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sentri.common import (
    ROOT, DATA, VEHICLES, Envelope, bounded_dict, canonical, database, db_path,
    digest, edge_port, fleet_port, initialise, initialise_db, now, public, stamp, verified,
)
from sentri.summary import explanation

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(
  id TEXT PRIMARY KEY, device TEXT NOT NULL, epoch TEXT NOT NULL, seq INTEGER NOT NULL,
  digest TEXT NOT NULL, envelope TEXT NOT NULL, receipt TEXT NOT NULL,
  vehicle TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', revision INTEGER NOT NULL DEFAULT 1,
  summary TEXT NOT NULL, summary_state TEXT NOT NULL DEFAULT 'pending',
  UNIQUE(device,epoch,seq)
);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, actor TEXT NOT NULL,
  case_id TEXT, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fleet_health(id INTEGER PRIMARY KEY CHECK(id=1), received TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS holds(vehicle TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), held_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, expires TEXT NOT NULL);
"""
REASONS = {
    "independent_context": "Timing deviation and independent dispatch evidence",
    "invalid_context_signature": "Dispatch context failed its integrity check",
    "unfamiliar_profile": "Unfamiliar operating profile",
    "stale_context": "Dispatch context expired",
    "shared_provenance": "Both observations share a provenance group",
    "degraded_clock": "Clock quality was too low",
    "missing_context": "Dispatch evidence unavailable",
    "uncorroborated_deviation": "Timing deviation lacked independent confirmation",
    "mismatched_vehicle": "Context belongs to a different vehicle",
}
COOKIE = "sentri_session"


def audit(conn, kind, actor, details, case_id=None):
    conn.execute("INSERT INTO audit(at,kind,actor,case_id,detail) VALUES(?,?,?,?,?)",
                 (stamp(), kind, actor, case_id, canonical(details).decode("ascii")))


def readable(row):
    case = dict(row)
    record = json.loads(case.pop("envelope"))
    decision = record["decision"]
    case.pop("digest", None)
    case.pop("device", None)
    case.pop("summary_state", None)
    case["decision"] = decision
    case["reason_text"] = REASONS.get(decision["reason"], decision["reason"].replace("_", " "))
    case["summary"] = json.loads(case["summary"])
    case["event_at"] = record["event_time"]
    case["verification"] = "verified"
    return case


class Fleet:
    def __init__(self):
        self.settings = initialise()
        self.path = db_path("fleet")
        self.key = public(DATA / "fleet/device.pub")
        self.login_blocked = 0
        self.login_attempt = 0.0
        initialise_db(self.path, SCHEMA)

    def ingest(self, raw):
        try:
            envelope = bounded_dict(raw)
            parsed = Envelope.model_validate_json(raw, strict=True)
            if parsed.decision.vehicle not in VEHICLES:
                raise ValueError("Unknown synthetic vehicle.")
            if not verified(self.key, envelope):
                raise ValueError("Signature verification failed.")
        except (ValueError, ValidationError) as error:
            with database(self.path) as conn:
                audit(conn, "evidence_rejected", "fleet_ingest", {"reason": "size_schema_or_signature"})
            return 400, {"detail": "Envelope rejected by schema or signature verification."}

        identity = (parsed.device_id, parsed.epoch, parsed.sequence)
        event_id = parsed.event_id
        record_digest = digest(envelope)
        with database(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            prior = conn.execute(
                "SELECT * FROM cases WHERE id=? OR (device=? AND epoch=? AND seq=?) ORDER BY id",
                (event_id, *identity)).fetchall()
            if prior:
                old = prior[0]
                if len(prior) == 1 and old["id"] == event_id and old["digest"] == record_digest:
                    audit(conn, "duplicate_suppressed", "fleet_ingest", {"sequence": parsed.sequence}, event_id)
                    return 200, {"state": "duplicate", "event_id": event_id,
                                 "digest": record_digest, "received_at": old["receipt"]}
                audit(conn, "identity_conflict", "fleet_ingest", {"submitted_event_id": event_id}, old["id"])
                return 409, {"detail": "The identifier already belongs to a different signed record."}
            receipt = stamp()
            summary = explanation(envelope["decision"])
            conn.execute("""INSERT INTO cases(id,device,epoch,seq,digest,envelope,receipt,vehicle,summary)
                         VALUES(?,?,?,?,?,?,?,?,?)""", (
                event_id, *identity, record_digest, canonical(envelope).decode("ascii"),
                receipt, parsed.decision.vehicle, canonical(summary).decode("ascii"),
            ))
            audit(conn, "evidence_verified", "fleet_ingest",
                  {"sequence": parsed.sequence, "digest": record_digest}, event_id)
        return 201, {"state": "verified", "event_id": event_id, "digest": record_digest, "received_at": receipt}

    def snapshot(self):
        with database(self.path) as conn:
            health = conn.execute("SELECT * FROM fleet_health WHERE id=1").fetchone()
            holds = {row["vehicle"]: dict(row) for row in conn.execute("SELECT * FROM holds")}
            counts = {row["status"]: row["total"] for row in conn.execute(
                "SELECT status,COUNT(*) total FROM cases GROUP BY status")}
            cases = [readable(row) for row in conn.execute("SELECT * FROM cases ORDER BY receipt DESC LIMIT 300")]
            audit_items = self.audit_rows(conn)
            duplicates = conn.execute("SELECT COUNT(*) FROM audit WHERE kind='duplicate_suppressed'").fetchone()[0]
        age = (now() - datetime.fromisoformat(health["received"])).total_seconds() if health else None
        fresh = age is not None and age < 5
        detail = json.loads(health["detail"]) if health else {}
        return {
            "synthetic": True, "observed_at": health["received"] if health else None, "fresh": fresh,
            "coverage": detail.get("coverage", "unknown"), "paused": detail.get("paused", False),
            "vehicles": [{"id": vehicle, "route": route, "hold": holds.get(vehicle),
                          "telemetry": None if vehicle in holds else detail.get("vehicles", {}).get(vehicle),
                          "open": sum(case["vehicle"] == vehicle and case["status"] != "resolved" for case in cases)}
                         for vehicle, route in VEHICLES.items()],
            "counts": counts, "cases": cases, "audit": audit_items, "duplicates": duplicates,
        }

    @staticmethod
    def audit_rows(conn, case_id=None):
        if case_id:
            rows = conn.execute("SELECT * FROM audit WHERE case_id=? ORDER BY id", (case_id,))
        else:
            rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 150")
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def act(self, event_id, command, payload):
        reason = payload.get("reason")
        revision = payload.get("revision")
        if not isinstance(reason, str) or not 3 <= len(reason.strip()) <= 240 or type(revision) is not int:
            raise HTTPException(422, "Enter a reason between 3 and 240 characters.")
        with database(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM cases WHERE id=?", (event_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Case not found.")
            if row["revision"] != revision:
                raise HTTPException(409, "Case changed. Refresh and try again.")
            vehicle = row["vehicle"]
            holding = conn.execute("SELECT case_id FROM holds WHERE vehicle=?", (vehicle,)).fetchone()
            status = row["status"]
            if command == "acknowledge" and status == "open":
                status = "acknowledged"
            elif command == "resolve" and status == "acknowledged" and not (holding and holding["case_id"] == event_id):
                status = "resolved"
            elif command == "hold" and status == "acknowledged" and not holding and (
                json.loads(row["envelope"])["decision"]["outcome"] in {"corroborated", "integrity"}
            ):
                conn.execute("INSERT INTO holds VALUES(?,?,?)", (vehicle, event_id, stamp()))
            elif command == "release" and holding and holding["case_id"] == event_id:
                conn.execute("DELETE FROM holds WHERE vehicle=?", (vehicle,))
            else:
                raise HTTPException(409, "This action is unavailable for the current case or vehicle.")
            conn.execute("UPDATE cases SET status=?,revision=revision+1 WHERE id=?", (status, event_id))
            audit(conn, command, "local_operator", {"reason": reason.strip(), "status": status, "vehicle": vehicle}, event_id)
            return {"case_id": event_id, "status": status, "revision": revision + 1}

    def export(self, event_id):
        with database(self.path) as conn:
            row = conn.execute("SELECT * FROM cases WHERE id=?", (event_id,)).fetchone()
            if not row:
                raise HTTPException(404, "Case not found.")
            return {
                "schema": "sentri.export.v1", "source": "synthetic",
                "envelope": json.loads(row["envelope"]), "digest": row["digest"],
                "receipt": row["receipt"], "revision": row["revision"], "status": row["status"],
                "verification": "verified", "audit": self.audit_rows(conn, event_id),
            }

    async def summarise(self):
        while True:
            with database(self.path) as conn:
                row = conn.execute("SELECT id,envelope FROM cases WHERE summary_state='pending' ORDER BY receipt LIMIT 1").fetchone()
            if row:
                summary = await explanation_async(json.loads(row["envelope"])["decision"])
                with database(self.path) as conn:
                    conn.execute("UPDATE cases SET summary=?,summary_state='complete' WHERE id=?",
                                 (canonical(summary).decode("ascii"), row["id"]))
            await asyncio.sleep(0.25 if row else 0.8)


async def explanation_async(decision):
    from sentri.summary import local_explanation
    return await local_explanation(decision)


def create_app():
    @asynccontextmanager
    async def lifespan(app):
        fleet = Fleet()
        app.state.fleet = fleet
        worker = asyncio.create_task(fleet.summarise())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.mount("/assets", StaticFiles(directory=ROOT/"sentri/web"), name="assets")

    @app.middleware("http")
    async def browser_headers(request: Request, call_next):
        reply = await call_next(request)
        reply.headers["X-Content-Type-Options"] = "nosniff"
        reply.headers["Referrer-Policy"] = "no-referrer"
        reply.headers["Content-Security-Policy"] = "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        if not request.url.path.startswith("/assets/"):
            reply.headers["Cache-Control"] = "no-store"
        return reply

    def internal(request):
        fleet = request.app.state.fleet
        if not secrets.compare_digest(request.headers.get("X-Sentri-Internal", ""), fleet.settings["internal_key"]):
            raise HTTPException(403, "Internal route.")
        return fleet

    def check_mutation(request):
        origin = request.headers.get("Origin")
        if origin not in {f"http://127.0.0.1:{fleet_port()}", f"http://localhost:{fleet_port()}"} or (
            request.headers.get("X-Sentri-Request") != "1"
        ):
            raise HTTPException(403, "Origin verification failed.")

    def authorised(request):
        fleet = request.app.state.fleet
        supplied = request.cookies.get(COOKIE, "")
        if not supplied or len(supplied) > 90:
            raise HTTPException(401, "Sign in with your local operator code.")
        with database(fleet.path) as conn:
            row = conn.execute("SELECT expires FROM sessions WHERE token=?", (sha256(supplied.encode()).hexdigest(),)).fetchone()
        if not row or row["expires"] <= stamp():
            raise HTTPException(401, "Local operator session expired.")
        return fleet

    async def forward(fleet, method, path, payload=None):
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{edge_port()}", timeout=2.5, trust_env=False,
                headers={"X-Sentri-Internal": fleet.settings["internal_key"]}) as client:
                result = await client.request(method, path, json=payload)
            return JSONResponse(result.json(), status_code=result.status_code)
        except (httpx.HTTPError, ValueError):
            return JSONResponse({"detail": "Edge is unavailable."}, status_code=503)

    @app.get("/")
    async def home():
        return FileResponse(ROOT/"sentri/web/index.html")

    @app.get("/health")
    async def health():
        return {"service": "fleet", "synthetic": True}

    @app.post("/api/session")
    async def session(request: Request, payload: dict, response: Response):
        import time
        check_mutation(request)
        fleet = request.app.state.fleet
        t = time.monotonic()
        if t < fleet.login_attempt:
            raise HTTPException(429, "Wait briefly before trying again.")
        code = payload.get("code", "")
        if not isinstance(code, str) or len(code) > 90 or not secrets.compare_digest(code.encode(), fleet.settings["operator_code"].encode()):
            fleet.login_blocked = min(fleet.login_blocked + 1, 5)
            fleet.login_attempt = t + min(10, fleet.login_blocked)
            raise HTTPException(401, "Local operator code did not match.")
        fleet.login_blocked = 0
        token = secrets.token_urlsafe(32)
        with database(fleet.path) as conn:
            conn.execute("DELETE FROM sessions WHERE expires <= ?", (stamp(),))
            conn.execute("INSERT INTO sessions VALUES(?,?)",
                         (sha256(token.encode()).hexdigest(), stamp(now()+timedelta(hours=12))))
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=43200)
        return {"actor": "local_operator"}

    @app.get("/api/fleet")
    async def snapshot(request: Request):
        return authorised(request).snapshot()

    @app.get("/api/edge")
    async def edge_status(request: Request):
        return await forward(authorised(request), "GET", "/internal/status")

    @app.post("/api/demo/{command}")
    async def demo(command: str, request: Request, data: dict):
        check_mutation(request)
        fleet = authorised(request)
        if command not in {"run", "pause", "reseed", "link", "duplicate"}:
            raise HTTPException(404)
        return await forward(fleet, "POST", f"/internal/control/{command}", data)

    @app.post("/api/cases/{event_id}/{action}")
    async def case_action(event_id: str, action: str, request: Request, payload: dict):
        check_mutation(request)
        return authorised(request).act(event_id, action, payload)

    @app.get("/api/cases/{event_id}/export")
    async def case_export(event_id: str, request: Request):
        payload = authorised(request).export(event_id)
        return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="sentri-{event_id}.json"'})

    @app.post("/internal/ingest")
    async def receive(request: Request):
        fleet = internal(request)
        chunks = bytearray()
        async for chunk in request.stream():
            chunks.extend(chunk)
            if len(chunks) > 16_384:
                raise HTTPException(413, "Envelope is too large.")
        status, result = fleet.ingest(bytes(chunks))
        return JSONResponse(result, status_code=status)

    @app.post("/internal/heartbeat")
    async def beat(request: Request, payload: dict):
        fleet = internal(request)
        coverage = payload.get("coverage")
        if coverage not in {"full", "degraded"} or type(payload.get("paused")) is not bool:
            raise HTTPException(422, "Invalid edge health record.")
        feeds = payload.get("vehicles", {})
        if not isinstance(feeds, dict) or not set(feeds) <= set(VEHICLES):
            raise HTTPException(422, "Invalid vehicle health feed.")
        for value in feeds.values():
            if not isinstance(value, dict) or set(value) != {"observed_at", "rate", "median_us"} or (
                not isinstance(value["observed_at"], str) or len(value["observed_at"]) > 40
                or type(value["rate"]) is not int or not 0 <= value["rate"] <= 2000
                or type(value["median_us"]) is not int or not 1 <= value["median_us"] <= 100000
            ):
                raise HTTPException(422, "Invalid vehicle health measurements.")
        with database(fleet.path) as conn:
            conn.execute("""INSERT INTO fleet_health VALUES(1,?,?) ON CONFLICT(id) DO UPDATE
                         SET received=excluded.received,detail=excluded.detail""",
                         (stamp(), canonical({"coverage":coverage, "paused":payload["paused"], "vehicles":feeds}).decode("ascii")))
        return {"ack": True}

    return app

