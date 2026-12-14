from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import tempfile
import time
from unittest.mock import patch

import psutil

import sentri.common as common
import sentri.edge as edge_module
import sentri.fleet as fleet_module
from sentri.detector import Profile, context_for, evaluate, window


def percent(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, min(len(ordered)-1, -int(-fraction * len(ordered) // 1) - 1))]


def classification(rows):
    tp = sum(expected and received for expected, received in rows)
    fp = sum(not expected and received for expected, received in rows)
    fn = sum(expected and not received for expected, received in rows)
    tn = len(rows) - tp - fp - fn
    precision = tp / max(tp+fp, 1)
    recall = tp / max(tp+fn, 1)
    return {"tp":tp,"fp":fp,"fn":fn,"tn":tn,"precision":precision,"recall":recall,
            "f1":2*precision*recall/max(precision+recall, 1e-9)}


def evaluate_benchmark(seed):
    fixtures = ("incident","maintenance","unknown","stale","clock","shared","normal","shift")
    predictions, baseline, latencies, decision_writes = [], [], [], []
    abstentions = 0
    with tempfile.TemporaryDirectory(prefix="sentri-benchmark-") as state, (
        patch.object(common,"DATA",Path(state))
    ), patch.object(edge_module,"DATA",Path(state)), patch.object(fleet_module,"DATA",Path(state)):
        edge = edge_module.Edge()
        fleet = fleet_module.Fleet()
        edge.control("link", {"online":False})
        edge_process = psutil.Process()
        rss_peak = edge_process.memory_info().rss
        for repeat in range(16):
            for index, scenario in enumerate(fixtures):
                offset = repeat * len(fixtures) + index
                vehicle = list(common.VEHICLES)[(repeat+index) % len(common.VEHICLES)]
                timestamp = common.now()
                vehicle_rows = window(seed,offset,vehicle,scenario,timestamp)
                record = context_for(edge.context_key,f"bench-{offset}",vehicle,scenario,timestamp)
                start = time.perf_counter()
                decision = evaluate(vehicle_rows,record,edge.context_public,Profile(),f"bench-{offset}")
                mark = time.perf_counter()
                if decision["outcome"] in {"corroborated","review","integrity"}:
                    assert edge.append(decision) is not None
                    elapsed = time.perf_counter()
                    latencies.append((elapsed-start)*1000)
                    decision_writes.append((elapsed-mark)*1000)
                expected = scenario == "incident"
                predictions.append((expected, decision["outcome"] == "corroborated"))
                abstentions += decision["outcome"] == "review"
                comparator = evaluate(vehicle_rows,record,edge.context_public,Profile(),f"bench-{offset}",rules_only=True)
                baseline.append((expected, comparator["outcome"] == "corroborated"))
                rss_peak = max(rss_peak,edge_process.memory_info().rss)

        backlog = edge.status()["queued"]
        restored = edge_module.Edge()
        while queued := restored.pending():
            status, receipt = fleet.ingest(queued["envelope"].encode("ascii"))
            assert status == 201
            restored.record_receipt(queued, receipt)
        last = restored.pending(duplicate=True)
        status, receipt = fleet.ingest(last["envelope"].encode("ascii"))
        assert status == 200 and receipt["state"] == "duplicate"

        # Scheduler workload measured separately from the compact fixture run.
        restored.process.cpu_percent()
        started = time.perf_counter()
        initial = restored.observed
        windows = 40
        for index in range(windows):
            restored.cycle()
            time.sleep(max(0,started+(index+1)*0.25-time.perf_counter()))
            rss_peak = max(rss_peak,edge_process.memory_info().rss)
        rate=(restored.observed-initial)/(time.perf_counter()-started)
        cpu=restored.process.cpu_percent()
        cases = len(fleet.snapshot()["cases"])
        full, basic = classification(predictions), classification(baseline)
        reduction = (basic["fp"]-full["fp"])/max(basic["fp"],1)
        return {
            "seed":seed, "fixture_version":1, "policy_version":1, "intervals":len(predictions),
            "platform":platform.platform(), "python":platform.python_version(),
            "logical_cpu_count":os.cpu_count(), "full":full, "baseline":basic,
            "matched_recall":full["recall"]==basic["recall"], "false_escalation_reduction":reduction,
            "abstentions":abstentions,
            "latency_scope":"Window evaluation through local journal commit. No simulated network delay or pre-window wait.",
            "p95_ms":round(percent(latencies,.95),2),"p99_ms":round(percent(latencies,.99),2),
            "decision_to_journal_p95_ms":round(percent(decision_writes,.95),2),
            "supervised_observations_s":round(rate,2), "monitor_cpu_percent_one_logical_core":cpu,
            "benchmark_combined_process_peak_rss_mb":round(rss_peak/1024**2,2),
            "recovered_events":cases,"pending_before_restart":backlog,
            "duplicate_replays_suppressed":fleet.snapshot()["duplicates"],
        }


def main():
    parser=argparse.ArgumentParser(description="Evaluate the synthetic edge policy and replay recovery.")
    parser.add_argument("--seed", type=int, default=831)
    parser.add_argument("--output", default="benchmark-results.json")
    args=parser.parse_args()
    result=evaluate_benchmark(args.seed)
    output=Path(args.output)
    output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()

