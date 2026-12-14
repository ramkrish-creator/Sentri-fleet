# SENTRI Fleet

A local, simulation-first cybersecurity console for three commercial vehicles. SENTRI identifies timing changes, checks independent dispatch evidence, preserves signed incidents during uplink loss and gives operators a verified case history.

## Start in VS Code

Open this folder in VS Code. Run **Terminal → Run Task → SENTRI: Start**. The terminal prints the dashboard URL and your local operator code. The dashboard runs at [http://127.0.0.1:8000](http://127.0.0.1:8000). Enter the printed code on the sign-in screen.

Use **SENTRI: Setup** on a new machine before starting. On this laptop, the environment was created with the installed versions of the pinned Python packages. Use Python 3.12 if setting up a fresh environment.

~~~powershell
.\scripts\setup.ps1
.\scripts\start.ps1
.\scripts\test.ps1
.\scripts\demo.ps1
.\scripts\stop.ps1
~~~

If the exact pinned packages are already installed, use `.\scripts\setup.ps1 -UseInstalledPackages` when creating a fresh virtual environment. Without using PowerShell scripts:

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m sentri start
~~~

For an environment already configured, use `.\.venv\Scripts\python.exe -m sentri operator-code` to retrieve the local code. `stop` stops the managed processes and keeps state. `restart-edge` restarts only Edge. The desktop integration uses the VS Code tasks. The optional debugger configurations require the Python Debugger extension, and can be used after stopping the managed service on the corresponding port.

## Run the demo

Start with **Planned maintenance** and **Corroborated incident** for TRK-101. The maintenance window explains timing variation. The corroborated case has evidence from both domains. Open the case, acknowledge it and optionally hold the displayed analytics copy. The Edge monitor continues collecting and the application shows the reason and transition in audit.

Next, disconnect the uplink in the Simulator, run another corroborated incident and inspect the pending row under **Seed and edge evidence**. Run the **SENTRI: Restart edge** task, then reconnect and resubmit the signed incident. One Fleet case remains for the delivery. Use **Unknown profile** to show abstention. See [the five-minute demo](docs/demo_vid.mp4).

## Verify locally

~~~powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m tests.process_demo
.\.venv\Scripts\python.exe -m tests.browser_smoke
.\.venv\Scripts\python.exe -m benchmarks.run --output benchmark-results.json
.\.venv\Scripts\python.exe -m sentri verify-export C:\path\to\evidence.json
~~~

The process check creates its own temporary state and ports. The browser smoke test needs a local Chromium installation and permission to launch a fresh temporary headless profile. Use `--browser` with an executable path to choose another installed Chromium browser. See [the verified results](docs/verification.md).

## Configuration and troubleshooting

| Setting | Default and behaviour |
|---|---|
| `SENTRI_FLEET_PORT` | 8000, loopback dashboard and Fleet ingest |
| `SENTRI_EDGE_PORT` | 8001, loopback Edge service |
| `SENTRI_STATE` | `.sentri/` in this folder. Stores separate Edge and Fleet databases, keys, settings and service logs. Keep private. |
| `SENTRI_MODEL` | Unset. The app uses grounded template summaries. |
| `SENTRI_MODEL_PORT` | 11434 for an optional installed Ollama model on loopback. |

When changing ports or model settings, stop and start the app from the same configured PowerShell session. Use `$env:SENTRI_FLEET_PORT = '8080'` and `$env:SENTRI_EDGE_PORT = '8081'` if the defaults are busy. Never use externally bound URLs for this local demo. `.sentri/logs/edge.log` and `.sentri/logs/fleet.log` contain service startup and errors. Restarting Edge preserves queued records and the simulated link state. Use `link online` or the console to resume delivery.

To try model-assisted ordering, make a local model available in Ollama, set `$env:SENTRI_MODEL = 'your-installed-model'`, restart Fleet and create a new incident. Existing summaries remain as recorded. Failed or unsupported model output keeps a deterministic summary. No model installation is required for the demo.

### Signed profile updates

~~~powershell
.\.venv\Scripts\python.exe -m sentri sign-bundle 2 profile-v2.json --threshold 320
.\.venv\Scripts\python.exe -m sentri install-bundle profile-v2.json
.\.venv\Scripts\python.exe -m sentri rollback 1
~~~

Version 1 is the built-in baseline. Create updates from reviewed local configurations. Installation checks the signature and monotonic release history. Rollback is explicit and audited in the Edge database.

[Architecture and threat model](docs/architecture.md) · [Original implementation workflow](workflow.md)

