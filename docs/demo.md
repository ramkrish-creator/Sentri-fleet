# Five-minute SENTRI Fleet demonstration

1. **0:00–0:40 — Fleet visibility.** Open the dashboard from **SENTRI: Start** and enter the local operator code. Show the three fictional trucks and measured observation rate.
2. **0:40–1:30 — Compare decisions.** Run **Planned maintenance** for TRK-101 and observe the Edge reason with no incident. Run **Corroborated incident** for the same truck and open the case.
3. **1:30–2:15 — Take an operator action.** Enter a reason, acknowledge the case and hold the analytics copy. Check that the Fleet sample disappears while Edge keeps monitoring. Release the feed and view the audit entries.
4. **2:15–3:30 — Recover offline evidence.** Select **Disconnect uplink** and run a new corroborated incident. Under **Seed and edge evidence**, note its short ID and pending status. Run **SENTRI: Restart edge** in VS Code. Reopen the seed details if needed, reconnect and resubmit the latest signed event. Verify one case for the event and an incremented duplicate counter.
5. **3:30–4:20 — Show uncertainty.** Run **Unknown profile**, open the new review request and identify its reason and coverage state.
6. **4:20–5:00 — Verify evidence.** Download exported evidence from the chosen case. Run `python -m sentri verify-export <file>` with the project interpreter. Use the measured test results to explain the scope of the demonstration.

Use a fresh temporary instance for scripted acceptance checks. A normal application restart preserves all cases, queue state and audit history.

