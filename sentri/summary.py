import json
import os

import httpx

from sentri.common import setting_port

INTRO = {
    "corroborated": "Independent evidence supports operator investigation.",
    "review": "The monitor needs operator review because the available evidence is incomplete or uncertain.",
    "integrity": "A protected observation failed verification and was excluded.",
}
DETAIL = {
    "timing": "The vehicle timing window recorded a median of {median_us} μs over {samples} observations.",
    "context": "Verified dispatch context indicates {mode} mode with {health} health evidence.",
    "integrity": "The dispatch signature failed validation.",
}


def explanation(decision, order=None, mode="template", status="template_ready"):
    evidence = {item["id"]: item for item in decision["evidence"]}
    items = []
    for identity in order or list(evidence):
        item = evidence[identity]
        items.append({"evidence_id": identity, "text": DETAIL[item["kind"]].format(**item["facts"])})
    return {"mode": mode, "status": status, "intro": INTRO[decision["outcome"]], "claims": items}


async def local_explanation(decision, generator=None):
    model = os.environ.get("SENTRI_MODEL", "").strip()
    if not model and generator is None:
        return explanation(decision, status="local_model_disabled")
    candidates = [
        {"id": item["id"], "source": item["source"], "kind": item["kind"],
         "clock": item["clock"], "facts": item["facts"]} for item in decision["evidence"]
    ]
    facts = {"case_type": decision["outcome"], "reason": decision["reason"], "evidence": candidates}
    ids = {item["id"] for item in candidates}
    async def ollama(payload):
        port = setting_port("SENTRI_MODEL_PORT", 11434)
        model_input = {
            "model": model, "stream": False, "format": "json",
            "options": {"num_predict": 100, "temperature": 0},
            "prompt": "Order these evidence IDs for an analyst. Return only a JSON object with an evidence_ids array. Include every ID exactly once. " + json.dumps(payload),
        }
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            async with client.stream("POST", f"http://127.0.0.1:{port}/api/generate", json=model_input) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 12_000:
                        raise ValueError("model response exceeds limit")
        return json.loads(data)["response"]

    try:
        import asyncio
        result = await asyncio.wait_for((generator or ollama)(facts), timeout=6)
        if not isinstance(result, str) or len(result) > 1000:
            raise ValueError("invalid result")
        parsed = json.loads(result)
        order = parsed["evidence_ids"]
        if set(parsed) != {"evidence_ids"} or not isinstance(order, list) or len(order) != len(ids) or set(order) != ids:
            raise ValueError("unsupported evidence reference")
        return explanation(decision, order=order, mode="local_model_assisted", status="validated")
    except (httpx.HTTPError, ValueError, TypeError, KeyError, TimeoutError):
        return explanation(decision, status="local_model_fallback")

