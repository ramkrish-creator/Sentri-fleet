# SENTRI Fleet

**A simulation-first security layer for fleet operations when connectivity is unreliable.**

SENTRI Fleet monitors timing patterns across three fictional vehicles, checks anomalies against independently signed dispatch context, and creates tamper-evident incident records. When the uplink is unavailable, signed evidence is queued locally and delivered after connectivity returns.

> **HackZ'26 track alignment:** Supply Chain, Logistics & Product Authenticity Security. SENTRI focuses on the *fleet logistics and evidence-integrity* part of this track; it does not claim to authenticate physical products or cargo.

## SENTRI Fleet — Implementation Demo

A 4 min 21 sec walkthrough of fleet monitoring, incident corroboration, operator actions, offline evidence preservation, and recovery.

https://github.com/user-attachments/assets/1b34e675-a4d0-47b0-845f-5bd654a1481e

[Architecture & threat model](docs/architecture.md) · [Demo walkthrough](docs/demo.md) · [Verification results](docs/verification.md)

## Why this matters

A delayed or unusual vehicle event is not automatically malicious: planned maintenance, incomplete observations, and network outages can all affect what a fleet operator sees. At the same time, dispatch decisions and incident records need to remain verifiable when reports arrive late, are retried, or are delivered more than once.

SENTRI demonstrates a small, local-first design for that problem: **detect a deviation, corroborate it with separate evidence, preserve a signed record, and reconcile it safely when the connection comes back.**

## What SENTRI does

1. **Observes fleet activity.** A simulator produces telemetry for three fictional trucks. Edge evaluates timing windows and coverage rather than treating every deviation as an incident.
2. **Corroborates before escalating.** Edge checks the observation against separately signed dispatch context. Planned maintenance can explain a timing change; a corroborated deviation can become a review case.
3. **Preserves evidence offline.** Edge signs each incident with Ed25519 and commits it to a SQLite outbox with a monotonic sequence. A simulated uplink outage does not discard the queued event.
4. **Verifies on receipt.** Fleet verifies the signed event before storing it. Delivery is idempotent: a retry returns the existing receipt, while an identity conflict is rejected and audited.
5. **Keeps the operator in the loop.** Operators can review, acknowledge, hold or release the analytics feed, and inspect the resulting audit trail. Uncertain profiles remain review requests instead of being forced into a confident classification.

## Five-minute judge walkthrough

The repository includes a scripted walkthrough and a recorded demo. To reproduce the main flow locally:

| Demo moment | What to look for |
|---|---|
| Fleet overview | Three synthetic trucks and their observation status. |
| Planned maintenance vs. corroborated incident | The same vehicle can show a benign, explained timing change or a corroborated review case. Open the case to inspect its evidence. |
| Operator action | Acknowledge the case, hold the analytics copy, then release it. The audit trail records the operator action while Edge continues monitoring. |
| Uplink outage and recovery | Disconnect the simulated uplink, create an incident, and inspect its pending signed event. Restart Edge, reconnect, and resubmit. Fleet should retain one case and suppress the duplicate delivery. |
| Unknown profile | SENTRI raises a review request and exposes the uncertainty/coverage reason rather than inventing a confident result. |
| Evidence verification | Export a case and run `python -m sentri verify-export <path-to-evidence.json>`. |

The detailed, timestamped sequence is in [docs/demo.md](docs/demo.md).

## How the security boundary works

```mermaid
flowchart TD
  A["Synthetic vehicle observations"] --> B["Edge timing windows and policy"]
  C["Independently signed dispatch context"] --> B
  B --> D["Ed25519-signed SQLite outbox"]
  D -->|"Authenticated loopback delivery"| E["Fleet signature verification"]
  E --> F["Case, receipt and evidence database"]
  F --> G["Operator dashboard and audit trail"]
```

Security is part of the data path, not just a dashboard feature:

- Dispatch context and Edge incident envelopes use separate signing responsibilities.
- Fleet verifies an Edge signature before accepting an event into its case store.
- The persistent outbox and sequence tracking support retry after a simulated outage.
- Duplicate deliveries are idempotent; conflicting signed identities are rejected and audited.
- Operator actions require a local session, a reason, and same-origin mutation checks.
- Optional model-assisted summaries do not make detection or response decisions. Grounded templates remain available when no model is configured or model output is unsupported.

See the [architecture and defensive threat model](docs/architecture.md) for trust boundaries and failure handling.

## Run locally on Windows

**Prerequisites:** Python 3.12 and PowerShell. VS Code is recommended because the project includes convenient SENTRI tasks.

1. Clone the repository and open its folder in VS Code.
2. In a PowerShell terminal, create the environment and install the pinned dependencies:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Start the local services:

   ```powershell
   .\.venv\Scripts\python.exe -m sentri start
   ```

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Use the operator code printed by the start command. To retrieve it again:

   ```powershell
   .\.venv\Scripts\python.exe -m sentri operator-code
   ```

Alternatively, use **Terminal → Run Task → SENTRI: Setup** on a new machine, followed by **SENTRI: Start**. The task-based workflow also provides **SENTRI: Restart edge** for the offline recovery demonstration.

## Verify the implementation

Run the automated and process-level checks with the project interpreter:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tests.process_demo
.\.venv\Scripts\python.exe -m benchmarks.run --output benchmark-results.json
```

The recorded Windows verification reports **12 automated tests passed**. The synthetic benchmark used 128 intervals (seed 831), measured **1,500 observations/second** and **17.62 ms p95** from window evaluation through local journal commit. The process test recovered 96 queued events and suppressed one repeated delivery. These are measurements of this local synthetic prototype, not claims about a production fleet.

The browser smoke test and live Ollama inference were not verified in the recorded run. The browser test stopped during browser startup, and the application uses grounded template summaries when no model is configured. See [docs/verification.md](docs/verification.md) for the exact verification status.

## Technology

- **Python 3.12** — application and simulation logic
- **FastAPI + Uvicorn** — local Fleet and Edge services
- **SQLite** — persistent incident state, receipts, audit records and offline outbox
- **Ed25519 / `cryptography`** — signed dispatch context and incident evidence
- **Pydantic** — typed records and validation
- **HTML/JavaScript dashboard** — local operator workflow
- **PowerShell + VS Code tasks** — Windows setup and demo orchestration

## Scope and limitations

SENTRI is a **simulation-first prototype**. Its vehicles and event streams are synthetic; services communicate over loopback HTTP with a local service secret. It is not connected to real vehicles, does not control vehicles, and does not establish road-safety readiness, regulatory compliance, or physical cargo authenticity.

A real deployment would need authorised vehicle/dispatch integrations, protected device keys, independent OS/process isolation, mutual TLS between machines, a designed retention policy, operational monitoring, and appropriate security, privacy and safety assessments. The current demo is intended to make the trust model and offline evidence workflow inspectable—not to imply those production controls already exist.

---

**Project:** SENTRI Fleet · **Repository:** [ramkrish-creator/Sentri-fleet](https://github.com/ramkrish-creator/Sentri-fleet)
