# Local architecture and defensive threat model

~~~mermaid
flowchart TD
  V["Three synthetic vehicle observation streams"] --> E["Edge windows and deterministic policy"]
  C["Signed synthetic dispatch context"] --> E
  E --> J["SQLite signed outbox"]
  J -->|"Authenticated loopback delivery"| F["Fleet verification and case database"]
  F --> O["Operator dashboard and audit"]
  F --> S["Constrained summary worker"]
  S --> O
~~~

**Trust and responsibilities.** The simulator generates typed observation records. Dispatch uses a separate signing key and a bounded event-time window. Edge verifies context and evaluates fixed timing features, coverage and declared provenance. Each Edge case is signed with Ed25519 and committed into an outbox transaction with a monotonic sequence. Fleet verifies first, then atomically writes the case, receipt and original evidence. It accepts idempotent duplicates and detects identity conflicts. Only the Edge process can create its signing envelopes through normal app routes. Fleet's receiver loads the corresponding public key. The HTML client updates through same-origin polling. State-changing browser requests use an authenticated local session and a same-origin mutation check.

| Boundary or failure | Expected handling and limitation |
|---|---|
| Missing, stale or shared-origin inputs | An ambiguous timing deviation becomes a review case. Synthetic provenance is declared through the test fixture. |
| Invalid source or envelope signature | Context failure triggers an integrity record. Invalid ingest cannot occupy a valid event ID. A valid signature attributes a report to a provisioned signer. |
| WAN outage or local Fleet interruption | Edge persists its signed event and retries later. Fleet freshness is based on the last received heartbeat. |
| Edge disk or identity failure | Capacity gaps are counted. Write failures mark degraded status. Missing sequence state requires recovery of the original files. |
| Duplicate delivery or identifier conflict | Repeated verified records return the original receipt. Conflicting signed identities are rejected and audited. |
| Operator misuse | Local session, reason logging, explicit hold/release and revision checks. The simulator hold affects the application copy only. |
| Model timeout or unsupported claims | Template remains available. The local model orders known evidence. Validated facts supply the wording and no model output chooses policy or actions. |
| Local account or signing-key compromise | A Windows user who can read or edit the project state can access local credentials or modify records. This single-user prototype relies on the Windows user boundary. |

The current prototype uses loopback HTTP and a local service secret. A deployment across machines would require authorised integrations, independent process/user isolation, protected device keys, mTLS, an engineered retention policy and applicable safety, security and privacy assessments. The synthetic experiment supports no claim about actual vehicle coverage, compliance or road readiness.

