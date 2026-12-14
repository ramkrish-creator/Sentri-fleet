from __future__ import annotations

import asyncio
from datetime import timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import sentri.common as common
import sentri.edge as edge_module
import sentri.fleet as fleet_module
from sentri.common import database, digest, now, signed
from sentri.detector import Profile, context_for, evaluate, window
from sentri.edge import Edge
from sentri.fleet import Fleet
from sentri.summary import local_explanation


def decision_for(edge, scenario, run_id="test", vehicle="TRK-101", offset=0):
    instant = now()
    readings = window(410, offset, vehicle, scenario, instant)
    record = context_for(edge.context_key, run_id, vehicle, scenario, instant)
    return evaluate(readings, record, edge.context_public, Profile(), run_id)


class LocalTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(prefix="sentri-test-"))
        target = Path(temp)
        for module in (common, edge_module, fleet_module):
            self.enterContext(patch.object(module, "DATA", target))
        self.edge = Edge()
        self.fleet = Fleet()

    def test_fixture_outcomes(self):
        scenarios = json.loads((common.ROOT/"fixtures/scenarios.json").read_text())["scenarios"]
        for name, expected in scenarios.items():
            with self.subTest(scenario=name):
                decision = decision_for(self.edge, name)
                self.assertEqual(decision["outcome"], expected)
        self.assertEqual(decision_for(self.edge, "shared")["reason"], "shared_provenance")
        self.assertEqual(decision_for(self.edge, "stale")["reason"], "stale_context")

    def test_repeatable_observation_fixture(self):
        instant = now()
        params = (410, 3, "TRK-101", "normal", instant)
        self.assertEqual(window(*params), window(*params))
        self.assertNotEqual(window(*params), window(415, *params[1:]))

    def test_offline_restart_and_verified_idempotent_delivery(self):
        self.edge.control("link", {"online": False})
        self.edge.control("run", {"scenario": "incident", "vehicle": "TRK-101"})
        self.edge.cycle()
        queued = self.edge.pending()
        self.assertIsNotNone(queued)
        self.assertFalse(self.fleet.snapshot()["cases"])
        restarted = Edge()
        self.assertFalse(restarted.link)
        self.assertEqual(restarted.pending()["envelope"], queued["envelope"])
        status, first = self.fleet.ingest(queued["envelope"].encode())
        self.assertEqual(status, 201)
        restarted.record_receipt(queued, first)
        status, repeated = self.fleet.ingest(queued["envelope"].encode())
        self.assertEqual(status, 200)
        self.assertEqual(repeated["received_at"], first["received_at"])
        self.assertEqual(self.fleet.snapshot()["duplicates"], 1)
        self.assertEqual(len(self.fleet.snapshot()["cases"]), 1)

    def test_bad_signature_does_not_reserve_id(self):
        envelope = self.edge.append(decision_for(self.edge, "incident"))
        invalid = {**envelope, "signature": "00" * 64}
        self.assertEqual(self.fleet.ingest(common.canonical(invalid))[0], 400)
        self.assertEqual(self.fleet.ingest(common.canonical(envelope))[0], 201)

    def test_conflicting_signed_sequence_leaves_original(self):
        envelope = self.edge.append(decision_for(self.edge, "incident"))
        self.assertEqual(self.fleet.ingest(common.canonical(envelope))[0], 201)
        other = signed(self.edge.key, {**{k:v for k,v in envelope.items() if k!="signature"}, "event_id":"alternate"})
        self.assertEqual(self.fleet.ingest(common.canonical(other))[0], 409)
        snap = self.fleet.snapshot()
        self.assertEqual(len(snap["cases"]), 1)
        self.assertEqual(snap["audit"][0]["kind"], "identity_conflict")

    def test_wrong_receipt_does_not_acknowledge(self):
        self.edge.append(decision_for(self.edge, "incident"))
        pending = self.edge.pending()
        with self.assertRaises(ValueError):
            self.edge.record_receipt(pending, {"event_id":pending["event_id"], "digest":"bogus", "state":"verified"})
        self.assertEqual(self.edge.status()["queued"], 1)

    def test_capacity_gap_and_write_failure(self):
        with patch.object(edge_module, "MAX_QUEUE_BYTES", 16):
            self.assertIsNone(self.edge.append(decision_for(self.edge, "incident")))
        self.assertEqual(self.edge.status()["gaps"], 1)
        self.assertEqual(Edge().status()["gaps"], 1)
        with patch.object(self.edge, "append", side_effect=sqlite3.OperationalError("test storage case")):
            self.edge.control("run", {"scenario":"incident", "vehicle":"TRK-101"})
            with self.assertRaises(sqlite3.OperationalError):
                self.edge.cycle()
        self.assertEqual(self.edge.status()["queued"], 0)

    def test_operator_actions_and_signed_export(self):
        envelope = self.edge.append(decision_for(self.edge, "incident"))
        event_id = envelope["event_id"]
        self.fleet.ingest(common.canonical(envelope))
        for revision, command in enumerate(("acknowledge", "hold", "release", "resolve"), start=1):
            self.fleet.act(event_id, command, {"revision":revision,"reason":"Synthetic operator test"})
        exported = Fleet().export(event_id)
        self.assertEqual(exported["status"], "resolved")
        self.assertEqual(digest(exported["envelope"]), exported["digest"])
        self.assertTrue(common.verified(self.fleet.key, exported["envelope"]))
        self.assertEqual([a["kind"] for a in exported["audit"]][-4:], ["acknowledge","hold","release","resolve"])

    def test_bundle_signature_version_and_rollback(self):
        release_key = common.private(common.DATA/"release/policy.key")
        bundle = signed(release_key, dict(version=2, median_us=2000, mad_us=35, threshold_us=320))
        self.edge.install_bundle(bundle)
        self.assertEqual(Edge().profile.version, 2)
        with self.assertRaises(ValueError):
            self.edge.install_bundle({**bundle, "threshold_us":600})
        self.edge.rollback(1)
        self.assertEqual(Edge().profile.version, 1)
        with self.assertRaises(ValueError):
            self.edge.install_bundle(bundle)

    def test_optional_summary_only_uses_known_evidence(self):
        decision = decision_for(self.edge, "incident")
        async def valid(payload):
            return json.dumps({"evidence_ids": [r["id"] for r in reversed(payload["evidence"])]})
        async def invalid(_):
            return json.dumps({"evidence_ids":["invented"]})
        async def timeout(_):
            raise TimeoutError
        for generator, expected in [(valid,"local_model_assisted"),(invalid,"template"),(timeout,"template")]:
            result = asyncio.run(local_explanation(decision, generator))
            self.assertEqual(result["mode"], expected)
            self.assertEqual({c["evidence_id"] for c in result["claims"]}, {e["id"] for e in decision["evidence"]})

    def test_local_api_origin_and_session(self):
        with TestClient(fleet_module.create_app()) as client:
            headers = {"Origin":f"http://127.0.0.1:{common.fleet_port()}","X-Sentri-Request":"1"}
            self.assertEqual(client.get("/api/fleet").status_code, 401)
            code = self.fleet.settings["operator_code"]
            self.assertEqual(client.post("/api/session", json={"code":code}).status_code, 403)
            self.assertEqual(client.post("/api/session", headers=headers, json={"code":code}).status_code, 200)
            self.assertEqual(client.get("/api/fleet").status_code, 200)
            self.assertEqual(client.post("/internal/heartbeat", json={}).status_code, 403)

    def test_unapproved_identity_cannot_ingest(self):
        envelope = self.edge.append(decision_for(self.edge, "incident"))
        bad = signed(self.edge.key, {**{k:v for k,v in envelope.items() if k!="signature"}, "device_id":"unregistered"})
        self.assertEqual(self.fleet.ingest(common.canonical(bad))[0], 400)


if __name__ == "__main__":
    unittest.main()

