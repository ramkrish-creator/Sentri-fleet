# Verification on Windows

## Confirmed

- Twelve automated tests passed on Windows with Python 3.12.10.
- The separate process test passed. It covered loopback startup, maintenance, the simulated outage, Edge restart, preservation of the original digest, duplicate suppression, operator actions, the dashboard feed hold and release, signed evidence export and Fleet restart.
- The synthetic benchmark used 128 intervals at seed 831. It measured 1,500 observations per second and 17.62 ms p95 from window evaluation through the local journal commit. The process recovered 96 queued events and suppressed one repeated delivery.

## Pending desktop verification

Native Chrome timed out when connecting to the managed service on loopback. The headless Chrome test also stopped at browser startup with a crash reporter error. Retry from the normal VS Code terminal using the README start command. The browser sign-in, layout and rendering remain unverified. The process test exercised the application API rather than clicking through the browser. Live Ollama inference was not verified. The app uses grounded template summaries when no model is configured.

To reproduce, run the unit, process, browser and benchmark commands in the README.
