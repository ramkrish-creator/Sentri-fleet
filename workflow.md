# SENTRI Fleet implementation workflow

**Copy this file into the SENTRI Fleet project folder, open that folder in VS Code, and paste the kickoff prompt below into your coding assistant.** Keep a copy of the SENTRI Fleet report beside the workflow if available. This file contains the implementation decisions needed to proceed on its own.

~~~text
Read workflow.md completely and implement SENTRI Fleet in this VS Code workspace. Briefly inspect the repository and available runtimes, then build the working application in the order specified. Run the setup, application, required tests, and demonstration checks yourself using the integrated terminal. Fix failures and continue through the definition of done. Record any verification you could not complete and why.
~~~

## 1. Objective and scope

Build the complete **local, simulation-first SENTRI Fleet application**. An operator should be able to start it on a Windows laptop, observe three synthetic commercial vehicles, investigate an evidence-backed incident, simulate a network outage, restart the edge service, reconcile incidents after reconnection and verify the result in a browser.

Use the design in *SENTRI Fleet — Offline-capable cybersecurity monitoring for commercial logistics fleets*, especially Sections 5–6 and 9–16. The three differentiators are evidence corroboration across independent sources, signed offline recovery and explicit abstention on insufficient evidence.

Work only in the chosen SENTRI Fleet folder. Inspect the root, Git status and existing instructions such as AGENTS.md. Reuse relevant code and preserve existing work. If the folder is an unrelated project or the VS Code workspace has an ambiguous target, identify the conflict before creating files. Proceed in an empty intended folder or a clearly identified SENTRI Fleet repository. Keep work local. Never assume permission to push, publish, use real fleet data or send data to third-party services.

All live scenarios use **high-level synthetic observation records with fictional identifiers**. They model conditions such as unusual timing, missing context, poor clock quality or contradictory health observations. Implement receive-only software interfaces. The app has no hardware access, bus-write interface, attack tooling, real vehicle credentials, test traffic targeting a real service, or route to any vehicle control system. Treat a signature as evidence of source and integrity. Treat corroboration as evidence for analyst review. The only demo response changes the application's copy of an analytics feed. Acquisition, edge detection and evidence recording continue while a display feed is held.

The research report covers possible production stages. Deliver the whole local product in this workflow. Document OEM integration, V2X, managed PKI and mTLS, commercial datasets, GNNs, federated learning and post-quantum migration as later research or deployment work.

## 2. Windows and VS Code conventions

- Use PowerShell and supported Python 3.12 or another compatible installed version. Record the exact version verified. Build with FastAPI, Pydantic, Python's SQLite library, a maintained Ed25519 library and pytest. Pin compatible dependencies. Use native HTML, CSS and ES modules served by FastAPI so the default setup needs only Python and a browser. Keep browser assets local.
- Use a project-local `.venv` and invoke `.venv\Scripts\python.exe` directly. Avoid changing the machine execution policy, PATH, system Python, firewall or global packages. If `py` is unavailable, try the installed `python` launcher. If a required system runtime is genuinely missing, document the specific blocker and complete independent work.
- Default to fleet web/API at `http://127.0.0.1:8000` and edge service at `http://127.0.0.1:8001`. Support configurable ports and fail with an actionable message on collisions. Both bind to loopback. Use a separate edge data directory and fleet data directory. Initialise on first use and resume without resetting.
- Supply VS Code tasks for setup, start, stop and test. Use workspace-relative paths, project-local interpreters and Windows-safe quoting. Scripts must support paths with spaces, surface failures and exit with useful codes. Stop only processes the project started. Preserve all data by default. If offering a demo reset, require an explicit switch, validate the exact target directory and keep reset outside normal startup.
- Use same-origin browser requests to Fleet. Proxy only the specific demo controls and edge health requests required by the UI to a fixed loopback Edge origin. Implement demo control authentication and cross-origin request protections. One workable local flow uses a setup-generated operator code entered once in the browser to obtain an HttpOnly, SameSite session. Require a session and CSRF protection for operator or simulator mutations. Require a local secret on service-internal mutations, verify browser Host and Origin where applicable, and never expose private signing keys or internal credentials through browser config, logs, audit exports or examples. Document the single-user local threat model and shared-machine limits.
- Use the system interpreter only to create the virtual environment. Installing project dependencies is the only network requirement for the standard path. Provide template summaries for offline operation. Document optional model and browser test installation separately. Report tests that actually ran, including the browser and host used.

### Expected repository layout

~~~text
sentri-fleet/
  workflow.md
  README.md
  pyproject.toml
  requirements.txt
  .gitignore
  .env.example
  .vscode/
    tasks.json
    launch.json
  scripts/
    setup.ps1
    start.ps1
    stop.ps1
    test.ps1
    demo.ps1
  sentri/
    common/        # schemas, canonical encoding and configuration
    sim/           # seeded observation generator and scenario controls
    edge/          # acquisition, detector, policy, outbox and uploader
    fleet/         # ingest, cases, audit, summary jobs and web routes
    web/           # local HTML, styles and JavaScript modules
  fixtures/        # synthetic profiles, scenario manifests and expected outcomes
  tests/           # focused unit, integration and browser checks
  benchmarks/      # runner and report format
  docs/            # architecture, threat model, demo and deployment boundaries
  .sentri/         # ignored runtime state, logs, local config and secrets
~~~

Use existing names where they already provide these responsibilities. Do not create empty directories, unused abstractions or a separately deployable service for each component.

## 3. Processing design

~~~mermaid
flowchart TD
  A["Synthetic vehicle observations"] --> C["Edge window and evidence checks"]
  B["Signed synthetic fleet context"] --> C
  C --> D["Deterministic policy and signed outbox"]
  D --> E["Verified fleet ingest and cases"]
  E --> F["Operator dashboard and audit"]
  E --> G["Optional local explanation job"]
  G --> F
~~~

Run two processes. **Edge** runs the simulator, local validation, windowed detection, policy, persistent outbox and asynchronous uploader. **Fleet** runs ingest, the case and audit database, operator routes, the browser dashboard and a bounded summary worker. The demo disconnect switch interrupts only Edge → Fleet delivery. Keep Edge running during the outage. Also test a real Fleet process outage and restart. An independent edge status route or CLI can inspect pending incident counts when the Fleet process is down.

### Observation and evidence contract

| Record | Required content |
|---|---|
| Vehicle observation | Schema version, simulated vehicle ID, observation ID, source ID, provenance group, abstract signal family, observation timestamp, clock quality and bounded numeric facts |
| Fleet context | Schema version, vehicle ID, context ID, separate producer identity and provenance group, issuance and validity time, operating mode, enumerated health facts and signature |
| Decision | Vehicle, policy/profile versions, feature window, selected evidence IDs, reason codes, coverage and clock quality, outcome, severity, deterministic action and trace ID |
| Signed envelope | Schema version, device and key IDs, boot-independent epoch, sequence, event ID, event time, evidence digests, decision and signature |
| Fleet record | Receipt time, verification result, transport state, unique incident ID, revision, evidence, summary mode and audited operator disposition |

Define strict versioned Pydantic models. Enforce value ranges, sizes, allowed enums, time-zone-aware UTC timestamps and source registration. Declare producer independence using configured provenance groups. Reject unknown versions and invalid signatures on protected records. Derive trust from verification and configuration. Keep ground truth in benchmark manifests outside the runtime detector. Use a documented deterministic serialisation profile for signatures with JSON-safe primitive values, stable key ordering and no floating-point ambiguity. Use golden tests for signature encoding. Use wall time for evidence and monotonic time for durations, retry scheduling and performance measurements.

### Edge monitor

1. Generate virtual timing streams for three fictional trucks, with a nominal target of 500 observations per second each. Produce separate telematics/dispatch context with synthetic credentials and validity windows. Cap source state, input queues, evidence count and memory. Keep only a bounded in-memory observation history. Report accepted and rejected input counts, backlog, source coverage and dropped observations.
2. Aggregate every 250 ms. Use message-family counts, inter-arrival timing and robust per-profile statistics such as median and median absolute deviation with a floor for empty or zero-variance samples. Choose and document thresholds from separate calibration seeds. Freeze the active baseline. Track warm-up and shift as explicit state. Keep an independent basic rule path if a profile fails validation.
3. Match candidate events with authenticated same-vehicle context in a bounded event-time window. Start with a configurable maximum context age of two seconds and handle stale clocks, future dates, delayed context and source dependence explicitly. A second assertion from the same provenance group is one domain of evidence. Record clock quality and outcome reasons rather than silently guessing. Establish a comparable rules-and-timing baseline for evaluation.
4. Allow policy to select only the dispositions and actions below. A verified integrity failure on an authenticated source takes precedence over a maintenance explanation. Never claim to know which fictional ECU produced an observation from its signal family alone.

| Condition | Decision | Safe application behaviour |
|---|---|---|
| Ordinary timing with acceptable coverage | Routine | Update health and expire raw observations |
| Timing deviation with independently verified planned-service context and no contradictory integrity signal | Expected variation | Record the explanation or counter without a high-priority case |
| Candidate with independent supporting evidence | Corroborated incident | Persist signed evidence and make the case visible when delivery succeeds |
| Candidate with missing, stale, dependent, contradictory or unfamiliar evidence | Needs review | Record reason-coded abstention. Preserve evidence and limit confidence. |
| Verified integrity issue at an authenticated boundary | Integrity incident | Reject invalid protected data, preserve validation evidence and escalate according to policy |
| Monitor resource, configuration or time failure | Degraded monitoring | Keep safe basic checks available, count blind spots and expose health |

Create a small local profile/policy release workflow. Use a separate signing identity for versioned configuration bundles. Verify signature and compatibility before activation. Keep a last-known-good bundle. Support explicit rollback to an approved earlier bundle with an audit record and tests for invalid bundles. Use offline-reviewed fixtures to revise baselines.

### Offline journal and verified fleet ingest

- Use independent SQLite databases with WAL and transaction-scoped writes. In one edge transaction allocate the sequence, create the signed immutable envelope and commit the outbox row. Persist the device key and epoch across restarts with user-scoped local storage. If identity or sequence continuity is lost, surface a degraded state and require explicit re-enrolment. Use separate identities for the simulator context producer, device events and configuration signing.
- Configure a bounded outbox with an initial budget of 32 MB for retained event data. Track logical queued bytes and actual database sizes separately. Reserve capacity for critical incidents and gap accounting. Prioritise incidents, bound retry and backoff, and publish the oldest pending age. Use a small compact receipt/history policy and handle unacknowledged records, saturation and disk-write failures explicitly. A write failure must appear as degraded monitoring. Never report it as saved.
- The Fleet receiver verifies the canonical signature, registered key, schema and recorded identity before changing case state. Persist the envelope, receipt, case and ingest audit in one transaction. Use a uniqueness constraint for the event ID and for the device/epoch/sequence tuple. Keep original and retry bytes immutable. A byte-equivalent validated duplicate returns the original committed receipt without another case. A validly signed conflicting use of an identifier produces a conflict audit without altering the original. A rejected signature does not reserve an ID or prevent the authentic event from being accepted later.
- Return an acknowledgement only after the fleet transaction commits. Edge validates that the receipt matches the pending event and digest before marking delivery. Use per-event acknowledgement or a proven contiguous cursor so priority delivery never acknowledges missing records. Show queued, sent, acknowledged, rejected and conflict counts. Retry transient failures with capped jitter and stop retry loops on permanent errors without losing local diagnostic evidence.
- Add an append-only audit path for verified ingest, clock or coverage degradation, releases and operator actions. Preserve original case facts and prior decisions if late context is attached. Export JSON containing basic provenance, integrity outcomes, receipt times, revisions and versions. Include a local verification command or endpoint for exported signed evidence. Document the limits of local storage and signer trust. Keep system logs free of keys and raw telemetry payloads.


## 4. Fleet dashboard and operator workflow

Build a cohesive, responsive dashboard for a dispatcher or fleet-security analyst. Use a restrained warm neutral or ink palette with an accent for live status and distinct labels/icons for warnings. Prioritise readable data hierarchy, keyboard navigation, strong contrast and a layout that works at laptop and phone widths. Include empty, loading, stale, unexpected-error and disconnected views. Demo controls should sit in a labelled simulator panel.

| View or control | Required behaviour |
|---|---|
| Fleet overview | Show three fictional trucks with last observed time, coverage, source health, current operating mode and case counts. Keep visibility status separate from security severity. |
| Incident queue and history | Filter by vehicle, disposition and severity. Show event time, arrival time, latest revision and provenance state. Preserve history across browser refresh and process restart. |
| Case details | Show a timeline, evidence IDs and reason codes, coverage and confidence, signed record verification and summary mode. Use expandable details for technical payloads. |
| Operator review | Allow acknowledgement, resolution and permitted review transitions with actor, reason and timestamp. Use transaction protection against concurrent or stale changes. |
| Simulated feed hold and release | Hold only the reflected analytics feed for an eligible case after an explicit operator action. Persist and audit hold and release. Show why fleet values are stale while Edge and evidence collection continue. |
| Simulator panel | Expose scenario selection, start/pause, reseed with an explicit new run, disconnect/reconnect and resubmit one previously signed sample as a verification check. Keep controls scoped to synthetic state. Show edge state and cached Fleet status clearly. |
| Metrics | Show observed event and observation rates, decision latency percentiles, queue depth and age, processed/dropped totals, duplicate suppression and model/template status. Label time scope and sample counts. Use measured data or an explicit waiting-for-samples state. |
| Audit and export | Show chronological append-only records. Export a selected incident's signed evidence and disposition history as downloadable JSON. |

Use same-origin JSON requests and reconnecting SSE or bounded polling. Provide status announcements for failed actions and connection loss without overwhelming assistive technology. Avoid inserting telemetry or generated text as raw HTML. Test refresh/reconnect and confirm state exactly matches backend data.

### Evidence-linked summaries

Implement a deterministic template immediately when an incident is created. Deliver a separate durable background job that can enrich the summary using a locally installed model through a **fixed, configurable loopback-only endpoint**, such as Ollama. Make local model mode opt-in. The default works without a model, an API key or internet access. The job receives only enumerated facts, reason codes, known evidence IDs and permitted runbook entries. Give it no tools, secrets, filesystem access or action authority.

Define a narrow output schema with ordered evidence-linked claims and approved wording or runbook IDs. Validate references and any factual statements that can be verified before displaying them, and generate final display text from the verified facts where necessary. Show the summary source, with a clear template fallback on timeout, missing model, invalid output, unsupported assertion or exhausted retries. Set per-request size and time limits, cap concurrent jobs and never postpone case publication or policy.

## 5. Implement in this order

| Step | Work to complete | Exit check |
|---|---|---|
| 1. Bootstrap | Inspect repository. Create pinned environment, local config, VS Code tasks and an executable setup/start/test path. Establish initial independent Edge and Fleet services with health endpoints. | Both services start from a clean setup. Port conflicts fail cleanly. Local smoke test passes. |
| 2. Synthetic telemetry and schemas | Implement seeded scenario generation, virtual clock, profile fixtures, signed context, strict schema validation and trace IDs. | Repeat the same seed and compare deterministic observations. Invalid context is rejected and visible. |
| 3. Edge detection and policy | Implement fixed windows, profile baseline, provenance joins, uncertainty and state machine with bounded inputs. | Tests distinguish normal, maintenance lookalike, corroborated incident, unknown profile and missing context. |
| 4. Durable evidence | Add persisted Ed25519 keys, signed outbox, upload/retry, verified fleet transaction, acknowledgement and audit. | One offline incident survives Edge restart and becomes one case after reconnect. Repeat arrival produces the same committed receipt. |
| 5. Dashboard and operator actions | Connect the real services and persistence to the views. Support acknowledgement, case disposition, simulated feed hold/release and JSON export. | Execute normal and outage flows in a browser. Restart and verify persistent state and exported evidence. |
| 6. Explanation and releases | Add deterministic summaries, optional local model adapter, validation, signed profile/policy bundles and rollback. | Missing model and invalid outputs fall back. Invalid policy bundle leaves the approved version active. |
| 7. Evaluation and delivery | Run required tests, benchmarks and live demo. Write commands, limitations and measured output to the README and `docs/verification.md`. | Complete every required acceptance criterion or identify an actual unresolved failure with reproducible details. |

Start each step by checking the existing code. After implementation, execute its exit check and keep going. Use a horizontal slice through real services early. Place any synthetic stub only behind a tested injection seam. Do not complete the task with planned features hiding behind placeholder buttons, synthetic success banners or hardcoded metrics.

## 6. Scenario fixtures and acceptance tests

Create a named manifest per scenario with seed, scenario windows, expected disposition, eligible evidence and matching deadlines. Separate ground-truth data from generated observation payloads. Exercise the same production application entry points used by the UI. Run deterministic tests with isolated temporary state. Test recovery with actual persisted files and separate child processes.

| Required scenario | Expected visible and verified result |
|---|---|
| Three vehicles operate normally | Continuous coverage, bounded observation state, no incident and correct measured counters |
| Planned maintenance creates a timing lookalike | An authenticated fresh maintenance record explains timing variation and prevents unjustified escalation. Audit records the reason. |
| Independently corroborated candidate | One signed case with distinct provenance groups, an evidence timeline and a summary appears. Acknowledge it and export verifiable JSON. |
| Unknown profile or stale/shared-source context | Abstention with a specific reason and lower coverage or confidence. Reusing the same provenance group does not elevate the case. |
| Uplink off and Edge restart | Edge records a signed incident while Fleet stays stale. Restart Edge from the same database while the link remains unavailable. Confirm the pending event ID and signature are unchanged. |
| Reconnect and one duplicate delivery | Incident and audit reconcile once. Duplicate returns the same receipt and increments the diagnostic counter. Pending state clears after correct acknowledgement. |
| Fleet stops before receipt is received | Edge retains pending. Test both before-commit failure and lost acknowledgement after commit. Fleet restart yields a single persisted case. |
| Invalid synthetic evidence envelope | Bad signature, schema, unregistered key and identity mismatch fail ingest. A signed conflict leaves the original intact and produces an audit record. |
| Saturated queue, invalid clock, write failure | Degraded coverage or durability state is visible. Capacity and loss counters account for dropped work. No fabricated success. Use temporary state and injected faults. |
| Hold, release, operator review and export | Dashboard copy changes only after an operator action. The edge monitor keeps collecting and all transitions appear in audit. Case and hold state survive refresh and restart. |
| Optional summariser fails | Timeout, unavailable model, bad JSON and unsupported evidence links produce a marked deterministic template. Case creation and policy happen independently. |
| Safe package/run practices | Tests verify loopback defaults, cross-origin mutation rejection, intentional persistence, secret redaction and absence of vehicle actuator paths. |

Use pytest for schema, trust, feature windows, policy, state and recovery tests. Add a browser smoke test for the primary workflow or record equivalent checks in a real browser if automated browser support is unavailable. Use a fixed viewport near 1440×900 and a narrow viewport near 390×844. Check keyboard operation, text legibility, no major horizontal overflow, SSE or polling reconnection, and error banners. Include environment, seed, expected and observed result for each failed or skipped check. Choose controlled failure tests that verify the application’s defensive behaviour against synthetic records only.

### Benchmark gates

| Metric | Target and measurement |
|---|---|
| Event detection | At least 100 labelled scenario intervals across held-out seeds and vehicle profiles. Compare event-level precision, recall, F1 and false negatives. Initial synthetic targets are recall ≥90% and precision ≥85%. |
| Incremental value of corroboration | Compare rules/timing-only and full policy at a matched recall operating point. Target ≥30% fewer false escalations on defined mixed-context fixtures. Report absolute counts and abstentions. If recall cannot be matched, show the trade-off. |
| Processing | Test approximately 500 observations/s per vehicle and 1,500/s aggregate. For eligible cases with context already available, target P95 ≤500 ms and P99 ≤1 s from onset to durable decision. Separately report window-close-to-commit and decision-to-simulated response record with P95 ≤100 ms for the latter. |
| Resources | Record mean edge CPU as a fraction of one logical core, peak RSS, input rate, measured event and wire bytes, and peak queue depth. Initial planning targets are ≤30% of one core and ≤128 MB peak RSS for the monitor. State which processes are measured. |
| Offline integrity | Simulate a 30-minute outage with a controllable clock and test a real shorter interruption with restart. Require recovery of every event retained within quota, zero duplicate cases and visible accounting for any loss. |
| Explanation | Every displayed evidence reference resolves. Measure how often fallback is used and report unsupported-claim rejections. Record live local model status separately from deterministic test-provider results. |

Provide one reproducible command to run the benchmark and export JSON or CSV with the seed, fixture and configuration versions, environment, hardware, timing method and results. Publish target versus observed status. If a target fails, try a justified improvement and rerun. Preserve honestly disclosed limitations if remaining failures require different hardware, a larger corpus or real partner evidence.

## 7. Local run and demo handoff

Make the following commands work from the project root or update the README and VS Code tasks with the exact commands you verified. The project should also provide a direct Python module command for each key operation so a Windows script policy can be respected.

~~~powershell
.\scripts\setup.ps1
.\scripts\start.ps1
.\scripts\test.ps1
.\scripts\demo.ps1
.\scripts\stop.ps1
~~~

Use the Python executable in `.venv\Scripts` for development and debugging. The README must name the actual working VS Code tasks, local URLs, configuration knobs, logs and data layout. Give exact alternative commands for setup and startup if PowerShell scripts cannot run. Cover missing dependencies, port collisions, process restarts and optional model setup. Starting and stopping twice should be recoverable. Never delete case data as a side effect of restart.

| Time | Live demonstration |
|---|---|
| 0:00–0:40 | Open the fleet dashboard and identify the three vehicles, source status and synthetic mode. |
| 0:40–1:30 | Compare planned maintenance with a corroborated incident. Open evidence, assurance reasons and the initial explanation. |
| 1:30–2:15 | Acknowledge the case. Hold and release the demo analytics copy and show the audited result. |
| 2:15–3:30 | Disconnect the uplink, create a synthetic incident, show the signed pending record and restart Edge. Reconnect, then resubmit the same signed envelope. Show one Fleet case and duplicate accounting. |
| 3:30–4:20 | Trigger an unknown-profile or missing-context case and inspect the review reasons and observed latency. |
| 4:20–5:00 | Export and verify an evidence bundle. Present the actual benchmark results and the constraints that remain before a real-fleet pilot. |

## 8. Definition of done

- [ ] A clean Windows setup can start both services locally with one documented workflow from VS Code.
- [ ] A browser can complete the whole demo using synthetic data and persisted state with external connectivity disabled after setup.
- [ ] Edge detects and signs incidents while Fleet is unreachable. It recovers from restart, and Fleet verifies and deduplicates delivery.
- [ ] UI shows real evidence, uncertainty, history, audit and measured performance. Operator actions are authorised, auditable and scoped to the app.
- [ ] Template explanations render and fallback tests pass. Optional local inference is bounded, clearly labelled and integrated without changing the incident decision.
- [ ] Scripts, dependency pins, fixtures, tests, benchmark runner, README, architecture diagram, defensive threat model and five-minute demo are included and usable.
- [ ] Unit, integration and browser verification results are recorded. Failed, skipped or unverified items list the specific blocker, command or behaviour and its impact.
- [ ] Project files, runtime data and secrets follow local repository hygiene. The demo uses no real vehicles, real fleet datasets, external destinations or embedded credentials.

At handoff, give the user the start command, dashboard URL, demo invocation, test totals, measured benchmark outcomes and any outstanding limitations. Explain decisions that materially changed this workflow. Distinguish live local model verification from tests that exercised only the deterministic fallback or a test provider. Describe the result as a local prototype with synthetic evidence.

