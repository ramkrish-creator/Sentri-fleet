from dataclasses import dataclass
from datetime import timedelta
import random
import statistics

from sentri.common import Context, Observation, digest, signed, stamp, verified


@dataclass(frozen=True)
class Profile:
    version: int = 1
    median_us: int = 2000
    mad_us: int = 35
    threshold_us: int = 280


def window(seed, offset, vehicle, scenario, timestamp, size=125):
    rng = random.Random(f"{seed}:{vehicle}:{offset}")
    disturbance = scenario in {"incident", "maintenance", "unknown", "stale", "shared", "clock", "integrity", "shift"}
    midpoint = 2740 if disturbance else 2000
    clock = "degraded" if scenario == "clock" else "ok"
    return [
        Observation(
            vehicle=vehicle, observation_id=f"obs-{offset}-{index}", source="receiver",
            group="vehicle", signal="heartbeat", observed_at=timestamp, clock=clock,
            interval_us=midpoint + rng.randint(-80, 80),
        )
        for index in range(size)
    ]


def context_for(key, run_id, vehicle, scenario, timestamp):
    issued = timestamp - timedelta(seconds=8 if scenario == "stale" else 0)
    payload = {
        "version": 1, "vehicle": vehicle, "context_id": f"ctx-{run_id}",
        "producer": "dispatch", "group": "vehicle" if scenario == "shared" else "dispatch",
        "issued_at": stamp(issued), "valid_until": stamp(issued + timedelta(seconds=2)),
        "mode": "service" if scenario == "maintenance" else "unknown" if scenario == "unknown" else "trip",
        "health": "inconsistent" if scenario in {"incident", "shared"} else "normal",
    }
    record = signed(key, payload)
    if scenario == "integrity":
        record["signature"] = "00" * 64
    return record


def evaluate(observations, record, context_public_key, profile, run_id, rules_only=False):
    first = observations[0]
    timing = int(statistics.median(obs.interval_us for obs in observations))
    delta = abs(timing - profile.median_us)
    candidate = delta > max(profile.threshold_us, 6 * profile.mad_us)
    support = []
    evidence = [{
        "id": f"timing-{run_id}", "source": "vehicle", "kind": "timing", "clock": first.clock,
        "facts": {"samples": len(observations), "median_us": timing, "deviation_us": delta},
        "digest": digest([row.model_dump(mode="json") for row in observations]),
    }]
    outcome, reason, coverage = "routine", "ordinary_timing", "full"

    if rules_only:
        if candidate:
            outcome, reason, coverage = "corroborated", "baseline_threshold", "partial"
    elif record is not None and not verified(context_public_key, record):
        outcome, reason, coverage = "integrity", "invalid_context_signature", "degraded"
        support.append({
            "id": f"verify-{run_id}", "source": "verification", "kind": "integrity",
            "clock": first.clock, "digest": digest(record), "facts": {"result": "invalid_signature"},
        })
    elif candidate:
        outcome, reason, coverage = "review", "missing_context", "partial"
        if first.clock != "ok":
            reason, coverage = "degraded_clock", "degraded"
        elif record is not None:
            context = Context.model_validate(record)
            age = (first.observed_at - context.issued_at).total_seconds()
            if context.vehicle != first.vehicle:
                reason = "mismatched_vehicle"
            elif age < -0.25 or age > 2 or context.valid_until < first.observed_at:
                reason = "stale_context"
            elif context.group == first.group:
                reason = "shared_provenance"
            else:
                support.append({
                    "id": context.context_id, "source": "dispatch", "kind": "context",
                    "clock": first.clock, "digest": digest(record),
                    "facts": {"mode": context.mode, "health": context.health, "signature": "verified"},
                })
                if context.mode == "unknown":
                    reason = "unfamiliar_profile"
                elif context.mode == "service" and context.health == "normal":
                    outcome, reason, coverage = "expected", "planned_service", "full"
                elif context.health == "inconsistent":
                    outcome, reason, coverage = "corroborated", "independent_context", "full"
                else:
                    reason = "uncorroborated_deviation"

    return {
        "run_id": run_id, "vehicle": first.vehicle, "policy_version": str(profile.version),
        "profile": "synthetic-default" if reason != "unfamiliar_profile" else "unknown",
        "window_at": stamp(first.observed_at), "outcome": outcome,
        "severity": "high" if outcome in {"corroborated", "integrity"} else "medium",
        "reason": reason, "coverage": coverage, "evidence": evidence + support,
        "action": "queue_for_operator",
    }

