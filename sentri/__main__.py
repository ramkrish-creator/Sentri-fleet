from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
import psutil
import uvicorn

from sentri.common import (
    ROOT, DATA, SCENARIOS, VEHICLES, Bundle, atomic_write, canonical, digest,
    edge_port, fleet_port, initialise, private, public, read_json, signed, verified,
)

RUN = DATA / "processes.json"
SERVICES = ("fleet", "edge")


def active_process(role, record):
    if not record:
        return None
    try:
        process = psutil.Process(record["pid"])
        command = process.cmdline()
        args = list(command[-4:])
        if abs(process.create_time() - record["created"]) < 0.1 and args == ["-m", "sentri", "serve", role]:
            return process
    except (psutil.Error, KeyError, TypeError):
        pass
    return None


def inventory():
    recorded = read_json(RUN) if RUN.exists() else {}
    return {role: recorded[role] for role in SERVICES if active_process(role, recorded.get(role))}


def health_url(role):
    port = fleet_port() if role == "fleet" else edge_port()
    return f"http://127.0.0.1:{port}/health"


def ready(role, process):
    with httpx.Client(timeout=0.7, trust_env=False) as client:
        for _ in range(45):
            if process.poll() is not None:
                break
            try:
                response = client.get(health_url(role))
                if response.status_code == 200 and response.json().get("service") == role:
                    return
            except (httpx.HTTPError, ValueError):
                pass
            time.sleep(0.2)
    raise RuntimeError(f"{role.title()} did not start. Inspect .sentri/logs/{role}.log.")


def stop_tree(process):
    # Windows venv launchers can own a separate Python server process.
    try:
        descendants = process.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for child in reversed(descendants):
        try:
            child.terminate()
        except psutil.NoSuchProcess:
            pass
    try:
        process.terminate()
    except psutil.NoSuchProcess:
        pass
    _, alive = psutil.wait_procs([*descendants, process], timeout=5)
    if alive:
        raise RuntimeError("A managed SENTRI process did not stop within five seconds.")


def start(roles=SERVICES):
    settings = initialise()
    records = inventory()
    started = []
    try:
        for role in roles:
            if role in records:
                continue
            port = fleet_port() if role == "fleet" else edge_port()
            with socket.socket() as free:
                try:
                    free.bind(("127.0.0.1", port))
                except OSError as error:
                    raise RuntimeError(f"Port {port} is in use. Choose another port for {role}.") from error
            logs = DATA / "logs"
            logs.mkdir(exist_ok=True)
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            with (logs / f"{role}.log").open("ab") as log:
                process = subprocess.Popen(
                    [sys.executable, "-m", "sentri", "serve", role], cwd=ROOT,
                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    creationflags=flags, start_new_session=os.name != "nt",
                )
            started.append(process)
            records[role] = {"pid": process.pid, "created": psutil.Process(process.pid).create_time()}
            ready(role, process)
        atomic_write(RUN, canonical(records))
    except Exception:
        for process in started:
            if process.poll() is None:
                stop_tree(psutil.Process(process.pid))
        raise
    print(f"Fleet dashboard: http://127.0.0.1:{fleet_port()}")
    print(f"Local operator code: {settings['operator_code']}")
    print(f"Edge health: http://127.0.0.1:{edge_port()}/health")


def stop(roles=SERVICES):
    records = inventory()
    for role in reversed(roles):
        if role in records:
            process = active_process(role, records[role])
            if process:
                try:
                    stop_tree(process)
                except psutil.NoSuchProcess:
                    pass
            records.pop(role)
    if RUN.exists():
        atomic_write(RUN, canonical(records))
    print("Requested SENTRI services stopped. Data preserved.")


def edge_call(path, data=None):
    settings = initialise()
    with httpx.Client(base_url=f"http://127.0.0.1:{edge_port()}", timeout=4, trust_env=False,
                      headers={"X-Sentri-Internal": settings["internal_key"]}) as client:
        response = client.get(path) if data is None else client.post(path,json=data)
    if response.is_error:
        raise RuntimeError(response.json().get("detail", str(response.status_code)))
    return response.json()


def make_bundle(args):
    initialise()
    payload = {"version": args.version, "median_us": args.median,
               "mad_us": args.mad, "threshold_us": args.threshold}
    record = signed(private(DATA/"release/policy.key"), payload)
    Bundle.model_validate(record, strict=True)
    output = Path(args.output)
    with output.open("xb") as stream:
        stream.write(canonical(record))
    print(f"Signed profile written to {output.resolve()}")


def verify_export(path):
    payload = read_json(Path(path))
    envelope = payload.get("envelope", {})
    if not verified(public(DATA/"fleet/device.pub"), envelope) or digest(envelope) != payload.get("digest"):
        raise ValueError("Evidence digest or signature failed verification.")
    print(f"Verified signed envelope {envelope['event_id']} (sequence {envelope['sequence']}).")


def main():
    parser = argparse.ArgumentParser(prog="python -m sentri")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("start", "stop", "restart-edge", "operator-code", "status", "duplicate"):
        commands.add_parser(name)
    commands.add_parser("serve").add_argument("role", choices=SERVICES)
    run = commands.add_parser("scenario")
    run.add_argument("scenario", choices=SCENARIOS)
    run.add_argument("--vehicle", choices=VEHICLES, default="TRK-101")
    commands.add_parser("link").add_argument("state", choices=("online", "offline"))
    commands.add_parser("verify-export").add_argument("path")
    bundle = commands.add_parser("sign-bundle")
    bundle.add_argument("version", type=int)
    bundle.add_argument("output")
    bundle.add_argument("--median", type=int, default=2000)
    bundle.add_argument("--mad", type=int, default=35)
    bundle.add_argument("--threshold", type=int, default=280)
    commands.add_parser("install-bundle").add_argument("path")
    commands.add_parser("rollback").add_argument("version", type=int)
    args = parser.parse_args()
    cmd = args.command
    if cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    elif cmd == "restart-edge":
        stop(("edge",))
        start(("edge",))
    elif cmd == "operator-code":
        print(initialise()["operator_code"])
    elif cmd == "status":
        print(json.dumps(edge_call("/internal/status"), indent=2))
    elif cmd == "scenario":
        edge_call("/internal/control/run", {"scenario": args.scenario, "vehicle": args.vehicle})
        print(f"Queued {args.scenario} for {args.vehicle}.")
    elif cmd == "link":
        edge_call("/internal/control/link", {"online": args.state == "online"})
        print(f"Simulated uplink: {args.state}")
    elif cmd == "duplicate":
        edge_call("/internal/control/duplicate", {})
        print("Resubmitted last verified signed envelope.")
    elif cmd == "verify-export":
        verify_export(args.path)
    elif cmd == "sign-bundle":
        make_bundle(args)
    elif cmd == "install-bundle":
        result = edge_call("/internal/control/bundle", read_json(Path(args.path)))
        print(f"Active policy v{result['policy_version']}")
    elif cmd == "rollback":
        result = edge_call("/internal/control/rollback", {"version":args.version})
        print(f"Active policy v{result['policy_version']}")
    elif cmd == "serve":
        if args.role == "fleet":
            from sentri.fleet import create_app
            port = fleet_port()
        else:
            from sentri.edge import create_app
            port = edge_port()
        uvicorn.run(create_app(), host="127.0.0.1", port=port, access_log=False, log_level="info")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, httpx.HTTPError, psutil.Error) as error:
        print(f"SENTRI: {error}", file=sys.stderr)
        sys.exit(1)

