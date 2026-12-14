"""Exercise separate Windows processes and a persist/restart/reconnect cycle."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx

from sentri.common import ROOT


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def observed(check, *, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.15)
    raise AssertionError("Expected process state did not arrive in time.")


def main():
    with tempfile.TemporaryDirectory(prefix="sentri-process-") as temp:
        instance = Path(temp) / "state"
        fleet_port, edge_port = available_port(), available_port()
        while fleet_port == edge_port:
            edge_port = available_port()
        env = dict(os.environ, SENTRI_STATE=str(instance), SENTRI_FLEET_PORT=str(fleet_port),
                   SENTRI_EDGE_PORT=str(edge_port), SENTRI_MODEL="")
        base = f"http://127.0.0.1:{fleet_port}"

        def cli(*args):
            result = subprocess.run([sys.executable, "-m", "sentri", *args], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=30)
            if result.returncode:
                raise RuntimeError(f"Command {args[0]} failed: {result.stderr.strip()}")
            return result.stdout

        def get(client, path):
            response = client.get(path)
            response.raise_for_status()
            return response.json()

        try:
            cli("start")
            settings = json.loads((instance/"settings.json").read_text(encoding="utf-8"))
            with httpx.Client(base_url=base, timeout=4, trust_env=False,
                             headers={"Origin":base,"X-Sentri-Request":"1"}) as client:
                def post(path, value):
                    response=client.post(path, json=value)
                    response.raise_for_status()
                    return response.json()

                post("/api/session", {"code":settings["operator_code"]})
                assert len(get(client,"/api/fleet")["vehicles"]) == 3
                observed(lambda:get(client,"/api/fleet")["vehicles"][0]["telemetry"])
                post("/api/demo/run", {"scenario":"maintenance","vehicle":"TRK-101"})
                observed(lambda:get(client,"/api/edge")["last"].get("TRK-101",{}).get("outcome")=="expected")
                assert not get(client,"/api/fleet")["cases"]

                post("/api/demo/link", {"online":False})
                post("/api/demo/run", {"scenario":"incident","vehicle":"TRK-101"})
                pending = observed(lambda: next((r for r in get(client,"/api/edge")["recent"] if r["state"]=="pending"),None))
                assert not get(client,"/api/fleet")["cases"]
                cli("restart-edge")
                edge = get(client,"/api/edge")
                assert not edge["uplink"] and edge["recent"][0] == pending
                post("/api/demo/link", {"online":True})
                case = observed(lambda: next(iter(get(client,"/api/fleet")["cases"]),None))
                observed(lambda:get(client,"/api/edge")["queued"]==0)
                post("/api/demo/duplicate", {})
                fleet = get(client,"/api/fleet")
                assert len(fleet["cases"]) == 1 and fleet["duplicates"] == 1
                assert case["id"] == pending["event_id"]

                for revision, action in enumerate(("acknowledge","hold","release","resolve"),start=1):
                    post(f"/api/cases/{case['id']}/{action}", {"reason":"Process acceptance fixture","revision":revision})
                    vehicle = get(client,"/api/fleet")["vehicles"][0]
                    if action == "hold":
                        assert vehicle["hold"] and not vehicle["telemetry"]
                    if action == "release":
                        assert not vehicle["hold"] and vehicle["telemetry"]

                captured = get(client,f"/api/cases/{case['id']}/export")
                bundle = Path(temp)/"evidence.json"
                bundle.write_text(json.dumps(captured), encoding="utf-8")
                assert "Verified signed envelope" in cli("verify-export", str(bundle))
                cli("stop")
                cli("start")
                again = get(client,"/api/fleet")
                assert again["cases"][0]["id"] == case["id"] and again["cases"][0]["status"] == "resolved"
                print("PASS: Loopback startup, maintenance, outage, Edge restart, original digest, duplicate suppression, operator actions, feed hold/release, evidence export, and Fleet restart.")
        finally:
            cli("stop")


if __name__ == "__main__":
    main()

