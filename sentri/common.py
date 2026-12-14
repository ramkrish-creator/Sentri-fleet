from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("SENTRI_STATE", str(ROOT / ".sentri"))).resolve()
VEHICLES = {"TRK-101": "Western route", "TRK-202": "Depot transfer", "TRK-303": "Cold-chain lane"}
SCENARIOS = ("normal", "maintenance", "incident", "unknown", "stale", "shared", "clock", "integrity", "shift")
ID = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")]
HEX = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
SIGNATURE = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{128}$")]


def now():
    return datetime.now(UTC)


def stamp(value=None):
    return (value or now()).isoformat().replace("+00:00", "Z")


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(value):
    return sha256(canonical(value)).hexdigest()


def signed(key, payload):
    return {**payload, "signature": key.sign(canonical(payload)).hex()}


def verified(key, record):
    try:
        payload = {k: v for k, v in record.items() if k != "signature"}
        key.verify(bytes.fromhex(record["signature"]), canonical(payload))
        return True
    except (InvalidSignature, ValueError, TypeError, KeyError):
        return False


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def private(path):
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())


def public(path):
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(path.read_text(encoding="ascii")))


def setting_port(name, default):
    port = int(os.environ.get(name, default))
    if not 1024 <= port <= 65535:
        raise ValueError(f"{name} must be between 1024 and 65535")
    return port


def fleet_port():
    return setting_port("SENTRI_FLEET_PORT", 8000)


def edge_port():
    return setting_port("SENTRI_EDGE_PORT", 8001)


def db_path(kind):
    return DATA / kind / f"{kind}.sqlite3"


@contextmanager
def database(path):
    connection = sqlite3.connect(path, timeout=4)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA synchronous=FULL")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialise_db(path, schema):
    path.parent.mkdir(parents=True, exist_ok=True)
    with database(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(schema)


def initialise():
    DATA.mkdir(parents=True, exist_ok=True)
    settings_path = DATA / "settings.json"
    if settings_path.exists():
        return read_json(settings_path)
    keys = (
        ("edge/device.key", "fleet/device.pub"),
        ("sim/context.key", "edge/context.pub"),
        ("release/policy.key", "edge/policy.pub"),
    )
    if any((DATA / x).exists() for pair in keys for x in pair):
        raise RuntimeError("Partial or lost provisioning state. Restore the original settings and keys before starting.")
    for secret, known in keys:
        key = Ed25519PrivateKey.generate()
        atomic_write(DATA / secret, key.private_bytes_raw())
        atomic_write(DATA / known, key.public_key().public_bytes_raw().hex().encode("ascii"))
    settings = {
        "operator_code": secrets.token_urlsafe(12),
        "internal_key": secrets.token_hex(32),
        "epoch": secrets.token_hex(16),
    }
    atomic_write(settings_path, canonical(settings))
    return settings


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Observation(Record):
    version: Literal[1] = 1
    vehicle: ID
    observation_id: ID
    source: Literal["receiver"]
    group: Literal["vehicle"]
    signal: Literal["heartbeat"]
    observed_at: AwareDatetime
    clock: Literal["ok", "degraded"]
    interval_us: Annotated[int, Field(ge=1, le=100_000)]


class Context(Record):
    version: Literal[1]
    vehicle: ID
    context_id: ID
    producer: Literal["dispatch"]
    group: Literal["dispatch", "vehicle"]
    issued_at: AwareDatetime
    valid_until: AwareDatetime
    mode: Literal["trip", "service", "unknown"]
    health: Literal["normal", "inconsistent"]
    signature: SIGNATURE


class Evidence(Record):
    id: ID
    source: Literal["vehicle", "dispatch", "verification"]
    kind: Literal["timing", "context", "integrity"]
    digest: HEX
    clock: Literal["ok", "degraded"]
    facts: dict[str, str | int]


class Decision(Record):
    run_id: ID
    vehicle: ID
    policy_version: ID
    profile: ID
    window_at: AwareDatetime
    outcome: Literal["corroborated", "review", "integrity"]
    severity: Literal["high", "medium"]
    reason: ID
    coverage: Literal["full", "partial", "degraded"]
    evidence: Annotated[list[Evidence], Field(min_length=1, max_length=3)]
    action: Literal["queue_for_operator"]


class Envelope(Record):
    version: Literal[1]
    event_id: ID
    device_id: Literal["sentri-edge"]
    key_id: Literal["edge-v1"]
    epoch: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    sequence: Annotated[int, Field(ge=1)]
    event_time: AwareDatetime
    decision: Decision
    signature: SIGNATURE


class Bundle(Record):
    version: Annotated[int, Field(ge=1, le=10000)]
    median_us: Annotated[int, Field(ge=500, le=6000)]
    mad_us: Annotated[int, Field(ge=10, le=500)]
    threshold_us: Annotated[int, Field(ge=100, le=3000)]
    signature: SIGNATURE


def bounded_dict(record, *, limit=16_384):
    if len(record) > limit:
        raise ValueError("Record exceeds size limit")
    data = json.loads(record)
    if not isinstance(data, dict):
        raise ValueError("Record must be a JSON object")
    return data

