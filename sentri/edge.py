from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
import sqlite3
import statistics
import time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import httpx
import psutil
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sentri.common import (
    DATA, SCENARIOS, VEHICLES, Bundle, Decision, atomic_write, canonical, database,
    db_path, digest, fleet_port, initialise, initialise_db, now, private, public,
    signed, stamp, verified,
)
from sentri.detector import Profile, context_for, evaluate, window

logger = logging.getLogger("sentri.edge")
SCHEMA = """
CREATE TABLE IF NOT EXISTS identity(epoch TEXT NOT NULL, seq INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
  event_id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, envelope TEXT NOT NULL,
  digest TEXT NOT NULL, size INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'pending', created TEXT NOT NULL, priority INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS local_audit(
  id INTEGER PRIMARY KEY, created TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases(version INTEGER PRIMARY KEY, bundle TEXT NOT NULL);
"""
MAX_QUEUE_BYTES = 32 * 1024 * 1024
INCIDENT_RESERVE_BYTES = MAX_QUEUE_BYTES // 4


def get_setting(conn, key, default):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, canonical(value).decode("ascii")))


class Edge:
    def __init__(self):
        self.settings = initialise()
        self.path = db_path("edge")
        self.key = private(DATA / "edge/device.key")
        self.context_key = private(DATA / "sim/context.key")
        self.context_public = public(DATA / "edge/context.pub")
        self.policy_public = public(DATA / "edge/policy.pub")
        marker = DATA / "edge/provisioned"
        if marker.exists() and not self.path.exists():
            raise RuntimeError("Edge database missing. Restore the original sequence database before starting.")
        initialise_db(self.path, SCHEMA)
        with database(self.path) as conn:
            row = conn.execute("SELECT epoch FROM identity").fetchone()
            if not row:
                if marker.exists():
                    raise RuntimeError("Edge sequence state missing.")
                conn.execute("INSERT INTO identity VALUES(?, 0)", (self.settings["epoch"],))
            elif row["epoch"] != self.settings["epoch"]:
                raise RuntimeError("Edge epoch differs from local settings.")
            self.link = get_setting(conn, "link", True)
            self.gaps = get_setting(conn, "gaps", 0)
            self.profile = self.load_profile(conn)
        atomic_write(marker, b"1")
        self.paused = False
        self.pending_scenario = None
        self.seed = 410
        self.tick = 0
        self.observed = 0
        self.dropped = 0
        self.failure = None
        self.last = {}
        self.vehicle_feed = {}
        self.latencies = []
        self.reply = None
        self.retry = 0
        self.retry_after = 0.0
        self.heartbeat_after = 0.0
        self.process = psutil.Process()
        self.process.cpu_percent()
        self.cpu = 0.0
        self.started = time.monotonic()

    def load_profile(self, conn):
        active = get_setting(conn, "active_policy", 1)
        if active == 1:
            return Profile()
        row = conn.execute("SELECT bundle FROM releases WHERE version=?", (active,)).fetchone()
        try:
            payload = json.loads(row["bundle"])
            bundle = Bundle.model_validate(payload)
            if not verified(self.policy_public, payload):
                raise ValueError("invalid signature")
            return Profile(bundle.version, bundle.median_us, bundle.mad_us, bundle.threshold_us)
        except (ValueError, TypeError, KeyError):
            self.audit(conn, "policy_fallback", {"from": active, "to": 1})
            set_setting(conn, "active_policy", 1)
            return Profile()

    def audit(self, conn, action, detail):
        conn.execute("INSERT INTO local_audit(created,action,detail) VALUES(?,?,?)",
                     (stamp(), action, canonical(detail).decode("ascii")))

    def install_bundle(self, payload):
        bundle = Bundle.model_validate(payload, strict=True)
        if bundle.version == 1 or not verified(self.policy_public, payload):
            raise ValueError("Bundle signature or version is invalid.")
        with database(self.path) as conn:
            high = get_setting(conn, "highest_policy", 1)
            if bundle.version <= high:
                raise ValueError("New bundle version must exceed all prior activated releases.")
            conn.execute("INSERT INTO releases VALUES(?,?)", (bundle.version, canonical(payload).decode("ascii")))
            set_setting(conn, "highest_policy", bundle.version)
            set_setting(conn, "active_policy", bundle.version)
            self.audit(conn, "policy_activated", {"version": bundle.version})
            profile = self.load_profile(conn)
        self.profile = profile

    def rollback(self, version):
        with database(self.path) as conn:
            row = conn.execute("SELECT 1 FROM releases WHERE version=?", (version,)).fetchone()
            if version >= self.profile.version or (version != 1 and not row):
                raise ValueError("Choose an earlier approved version.")
            candidate = conn.execute("SELECT bundle FROM releases WHERE version=?", (version,)).fetchone()
            if candidate and not verified(self.policy_public, json.loads(candidate["bundle"])):
                raise ValueError("Approved bundle signature failed verification.")
            set_setting(conn, "active_policy", version)
            self.audit(conn, "policy_rollback", {"from": self.profile.version, "to": version})
            profile = self.load_profile(conn)
        self.profile = profile

    def append(self, decision):
        Decision.model_validate(decision)
        conn_bytes = len(canonical(decision)) + 1024
        high = decision["severity"] == "high"
        with database(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            used = conn.execute("SELECT COALESCE(SUM(size),0) FROM outbox WHERE state='pending'").fetchone()[0]
            cap = MAX_QUEUE_BYTES if high else MAX_QUEUE_BYTES - INCIDENT_RESERVE_BYTES
            if used + conn_bytes > cap:
                self.gaps += 1
                set_setting(conn, "gaps", self.gaps)
                self.audit(conn, "outbox_capacity_gap", {"run_id": decision["run_id"], "size": conn_bytes})
                return None
            sequence = conn.execute("UPDATE identity SET seq=seq+1 RETURNING seq").fetchone()["seq"]
            payload = {
                "version": 1, "event_id": uuid4().hex, "device_id": "sentri-edge", "key_id": "edge-v1",
                "epoch": self.settings["epoch"], "sequence": sequence, "event_time": stamp(), "decision": decision,
            }
            envelope = signed(self.key, payload)
            encoded = canonical(envelope)
            conn.execute("INSERT INTO outbox(event_id,seq,envelope,digest,size,created,priority) VALUES(?,?,?,?,?,?,?)",
                         (payload["event_id"], sequence, encoded.decode("ascii"), digest(envelope),
                          len(encoded), payload["event_time"], int(high)))
            self.audit(conn, "incident_queued", {"event_id": payload["event_id"], "sequence": sequence})
            return envelope

    def control(self, command, data):
        if command == "run":
            scenario = data.get("scenario")
            vehicle = data.get("vehicle")
            if scenario not in SCENARIOS or vehicle not in VEHICLES:
                raise ValueError("Select a known scenario and vehicle.")
            if self.pending_scenario:
                raise ValueError("Wait for the current scenario to finish.")
            self.pending_scenario = (scenario, vehicle, uuid4().hex[:16])
            self.paused = False
        elif command == "link":
            link = data.get("online")
            if not isinstance(link, bool):
                raise ValueError("online must be a boolean.")
            with database(self.path) as conn:
                set_setting(conn, "link", link)
                self.audit(conn, "uplink_restored" if link else "uplink_interrupted", {})
            self.link = link
            self.retry_after = 0.0
            self.heartbeat_after = 0.0
        elif command == "pause":
            self.paused = not self.paused
        elif command == "reseed":
            seed = data.get("seed")
            if type(seed) is not int or not 0 <= seed <= 1_000_000:
                raise ValueError("Seed must be an integer between 0 and 1000000.")
            if self.pending_scenario:
                raise ValueError("Wait until the current scenario finishes before reseeding.")
            self.seed = seed
            self.tick = 0
            with database(self.path) as conn:
                self.audit(conn, "simulator_reseeded", {"seed": seed})
        elif command == "bundle":
            self.install_bundle(data)
        elif command == "rollback":
            version = data.get("version")
            if type(version) is not int:
                raise ValueError("Version must be an integer.")
            self.rollback(version)
        else:
            raise ValueError("Unsupported command.")
        return self.status()

    def cycle(self):
        if self.paused:
            return
        start = time.perf_counter()
        tick_time = now()
        self.tick += 1
        active = self.pending_scenario
        self.pending_scenario = None
        for vehicle in VEHICLES:
            scenario = active[0] if active and active[1] == vehicle else "normal"
            run_id = active[2] if active and active[1] == vehicle else f"tick-{self.tick}"
            observations = window(self.seed, self.tick, vehicle, scenario, tick_time)
            self.observed += len(observations)
            self.vehicle_feed[vehicle] = {
                "observed_at": stamp(tick_time),
                "rate": len(observations) * 4,
                "median_us": int(statistics.median(item.interval_us for item in observations)),
            }
            if active and active[1] == vehicle:
                context = context_for(self.context_key, run_id, vehicle, scenario, tick_time)
                decision = evaluate(observations, context, self.context_public, self.profile, run_id)
                if decision["outcome"] in {"corroborated", "review", "integrity"}:
                    recorded = self.append(decision)
                    self.last[vehicle] = {
                        "outcome": decision["outcome"], "reason": decision["reason"],
                        "at": stamp(tick_time), "event_id": recorded["event_id"] if recorded else None,
                        "coverage": decision["coverage"], "saved": recorded is not None,
                    }
                else:
                    self.last[vehicle] = {"outcome": decision["outcome"], "reason": decision["reason"],
                                          "at": stamp(tick_time), "coverage": decision["coverage"], "saved": True}
            else:
                decision = evaluate(observations, None, self.context_public, self.profile, run_id)
                if decision["outcome"] == "review":
                    # Suppress repeated windows of a persistent condition while retaining its evidence.
                    previous = self.last.get(vehicle, {})
                    if previous.get("reason") != decision["reason"]:
                        recorded = self.append(decision)
                        self.last[vehicle] = {"outcome": decision["outcome"], "reason": decision["reason"],
                                              "at": stamp(tick_time), "coverage": decision["coverage"], "saved": recorded is not None}
        self.latencies.append(round((time.perf_counter() - start) * 1000, 2))
        self.latencies = self.latencies[-240:]

    def status(self):
        with database(self.path) as conn:
            counts = {r["state"]: r["total"] for r in conn.execute(
                "SELECT state,COUNT(*) total FROM outbox GROUP BY state")}
            oldest = conn.execute("SELECT MIN(created),COALESCE(SUM(size),0) FROM outbox WHERE state='pending'").fetchone()
            recent = [dict(row) for row in conn.execute(
                "SELECT event_id,seq,state,created,digest FROM outbox ORDER BY seq DESC LIMIT 8")]
        samples = sorted(self.latencies)
        return {
            "uplink": self.link, "paused": self.paused, "queued": counts.get("pending", 0),
            "acknowledged": counts.get("acknowledged", 0), "rejected": counts.get("rejected", 0),
            "oldest_pending": oldest[0], "queued_bytes": oldest[1], "gaps": self.gaps,
            "observations": self.observed, "dropped": self.dropped, "failure": self.failure,
            "last": self.last, "recent": recent, "last_receipt": self.reply,
            "policy_version": self.profile.version, "cpu_percent": self.cpu,
            "rss_mb": round(self.process.memory_info().rss / 1024**2, 1),
            "observations_per_second": round(self.observed / max(time.monotonic()-self.started, 1), 1),
            "window_p95_ms": samples[max(0, (95 * len(samples) + 99)//100 - 1)] if samples else None,
            "samples": len(samples), "seed": self.seed,
        }

    def pending(self, duplicate=False):
        with database(self.path) as conn:
            order = "seq DESC" if duplicate else "priority DESC, seq ASC"
            state = "acknowledged" if duplicate else "pending"
            row = conn.execute(f"SELECT * FROM outbox WHERE state=? ORDER BY {order} LIMIT 1", (state,)).fetchone()
            return dict(row) if row else None

    def record_receipt(self, row, receipt):
        if (receipt.get("event_id"), receipt.get("digest")) != (row["event_id"], row["digest"]):
            raise ValueError("Fleet acknowledgement does not identify the queued envelope.")
        if receipt.get("state") not in {"verified", "duplicate"}:
            raise ValueError("Fleet acknowledgement does not confirm a verified commit.")
        with database(self.path) as conn:
            conn.execute("UPDATE outbox SET state='acknowledged' WHERE event_id=? AND state='pending'", (row["event_id"],))
            self.audit(conn, "receipt_confirmed", {"event_id": row["event_id"], "state": receipt["state"]})
            conn.execute("""DELETE FROM outbox WHERE state!='pending' AND seq NOT IN
                         (SELECT seq FROM outbox WHERE state!='pending' ORDER BY seq DESC LIMIT 256)""")
            conn.execute("DELETE FROM local_audit WHERE id <= (SELECT MAX(id)-4000 FROM local_audit)")
        self.reply = receipt

    async def send(self, client, duplicate=False):
        row = self.pending(duplicate)
        if not row:
            return None
        response = await client.post("/internal/ingest", content=row["envelope"],
                                     headers={"Content-Type":"application/json"})
        if response.status_code in {400, 409, 413, 422}:
            with database(self.path) as conn:
                conn.execute("UPDATE outbox SET state='rejected' WHERE state='pending' AND event_id=?", (row["event_id"],))
                self.audit(conn, "fleet_rejected", {"event_id": row["event_id"], "status": response.status_code})
            self.reply = {"state": "rejected", "event_id": row["event_id"]}
            return self.reply
        response.raise_for_status()
        self.record_receipt(row, response.json())
        return self.reply

    async def monitor(self):
        next_time = time.monotonic()
        while True:
            try:
                self.cycle()
            except (sqlite3.Error, OSError, ValueError):
                self.failure = "A monitor or journal error occurred. Inspect Edge logs."
                logger.exception("Edge cycle failed")
            next_time += 0.25
            delay = next_time - time.monotonic()
            if delay < -0.25:
                self.dropped += int(-delay // 0.25) * 125 * len(VEHICLES)
                next_time = time.monotonic()
                delay = 0.0
            await asyncio.sleep(max(0, delay))

    async def uploader(self):
        headers = {"X-Sentri-Internal": self.settings["internal_key"]}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{fleet_port()}", headers=headers, timeout=1.2,
                                     trust_env=False) as client:
            while True:
                current = time.monotonic()
                if self.link and current >= self.retry_after:
                    try:
                        if current >= self.heartbeat_after:
                            reply = await client.post("/internal/heartbeat", json={
                                "at": stamp(), "coverage": "degraded" if self.failure else "full", "paused": self.paused,
                                "vehicles": self.vehicle_feed})
                            reply.raise_for_status()
                            self.cpu = round(self.process.cpu_percent(), 1)
                            self.heartbeat_after = current + 2
                        if self.link:
                            await self.send(client)
                        self.retry = 0
                    except (httpx.HTTPError, ValueError, sqlite3.Error, OSError):
                        self.retry += 1
                        self.retry_after = current + min(8, 0.3 * 2 ** min(self.retry, 5)) + (self.tick % 7) / 100
                await asyncio.sleep(0.12)


def create_app():
    @asynccontextmanager
    async def lifespan(app):
        edge = Edge()
        app.state.edge = edge
        tasks = [asyncio.create_task(edge.monitor()), asyncio.create_task(edge.uploader())]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    def get_edge(request):
        from secrets import compare_digest
        edge = request.app.state.edge
        if not compare_digest(request.headers.get("X-Sentri-Internal", ""), edge.settings["internal_key"]):
            raise HTTPException(403, "Internal route.")
        return edge

    @app.get("/health")
    async def health():
        return {"service": "edge", "synthetic": True}

    @app.get("/internal/status")
    async def status(request: Request):
        return get_edge(request).status()

    @app.post("/internal/control/{command}")
    async def control(command: str, request: Request, payload: dict):
        edge = get_edge(request)
        try:
            if command == "duplicate":
                if not edge.link:
                    raise ValueError("Reconnect uplink first.")
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{fleet_port()}", timeout=2,
                    headers={"X-Sentri-Internal": edge.settings["internal_key"]}, trust_env=False) as client:
                    if await edge.send(client, duplicate=True) is None:
                        raise ValueError("There is no verified record to resubmit yet.")
                return edge.status()
            return edge.control(command, payload)
        except ValueError as error:
            return JSONResponse({"detail": str(error)}, status_code=400)
        except (httpx.HTTPError, sqlite3.Error, OSError):
            return JSONResponse({"detail": "Edge could not complete the operation."}, status_code=503)

    return app

