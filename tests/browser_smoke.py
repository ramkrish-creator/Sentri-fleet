"""Run the actual dashboard JavaScript in a fresh local Chromium profile."""

from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from fastapi.responses import HTMLResponse, PlainTextResponse
import httpx
import uvicorn

from sentri.common import DATA, ROOT, canonical, fleet_port, initialise
from sentri.edge import Edge
from sentri.fleet import Fleet, create_app
from tests.process_demo import available_port
from tests.test_local import decision_for

SCRIPT = """
const result = document.getElementById("result");
const find = (id) => document.getElementById(id);
const pause = (ms) => new Promise(resolve => setTimeout(resolve, ms));
async function waitFor(predicate, label) {
  for (let n = 0; n < 120; n += 1) {
    const value = predicate();
    if (value) return value;
    await pause(40);
  }
  throw new Error(label);
}
function fits() {
  const html = document.documentElement;
  return html.scrollWidth <= html.clientWidth + 1;
}
async function run() {
  await waitFor(() => find("login") && !find("login").hidden, "sign-in form");
  const code = await fetch("/_fixture_code").then(response => response.text());
  find("code").value = code;
  find("login-form").requestSubmit();
  await waitFor(() => find("workspace") && !find("workspace").hidden, "dashboard after login");
  await waitFor(() => find("vehicles").querySelectorAll(".row").length === 3, "three truck cards");
  if (!fits()) throw new Error("desktop viewport overflows");
  const first = await waitFor(() => find("cases").querySelector("button"), "verified case list");
  first.click();
  await waitFor(() => find("detail").textContent.includes("Signature verified"), "case signature state");
  if (!find("detail").textContent.includes("acknowledged")) {
    const input = find("detail").querySelector("input");
    input.value = "Browser smoke test";
    const submit = [...find("detail").querySelectorAll("button")].find(button => button.value === "acknowledge");
    submit.click();
    await waitFor(() => find("detail").textContent.includes("acknowledged"), "acknowledgement state");
  }
  if (!fits()) throw new Error("case details overflow");
  if (!find("detail").querySelector("a").href.includes("/export")) throw new Error("export action missing");
  result.textContent = "PASS: sign-in, three vehicles, verified evidence, acknowledgement and export link.";
}
run().catch(error => { result.textContent = "FAIL: " + error.message; });
"""


def serve():
    # The browser fixture has a test-only sign-in endpoint. Never run it
    # against the normal application state or an existing data directory.
    marker = DATA.parent / ".sentri-browser-fixture"
    if DATA.name != "state" or not marker.is_file() or DATA.exists():
        raise SystemExit("Run browser_smoke without --serve to create isolated test state.")
    state = initialise()
    edge = Edge()
    fleet = Fleet()
    envelope = edge.append(decision_for(edge,"incident"))
    assert fleet.ingest(canonical(envelope))[0] == 201
    app = create_app()

    @app.get("/_smoke", response_class=HTMLResponse)
    def smoke():
        original = (ROOT/"sentri/web/index.html").read_text(encoding="utf-8")
        return original.replace("</body>", '<p id="result">RUNNING</p><script defer src="/_smoke.js"></script></body>')

    @app.get("/_smoke.js")
    def smoke_script():
        return PlainTextResponse(SCRIPT, media_type="text/javascript")

    @app.get("/_fixture_code")
    def code():
        return PlainTextResponse(state["operator_code"])

    uvicorn.run(app, host="127.0.0.1", port=fleet_port(), access_log=False, log_level="error")


def main():
    args = ArgumentParser()
    args.add_argument("--serve", action="store_true")
    args.add_argument("--browser", help="Path to Chrome or Edge")
    parsed = args.parse_args()
    if parsed.serve:
        serve()
        return
    chrome = Path(parsed.browser or "C:/Program Files/Google/Chrome/Application/chrome.exe")
    if not chrome.is_file():
        raise SystemExit("Provide --browser with the installed Chromium browser executable.")
    with tempfile.TemporaryDirectory(prefix="sentri-browser-") as temp:
        root = Path(temp)
        (root / '.sentri-browser-fixture').touch()
        port = available_port()
        url = f"http://127.0.0.1:{port}"
        env = dict(os.environ,SENTRI_STATE=str(root/"state"),SENTRI_FLEET_PORT=str(port),SENTRI_EDGE_PORT=str(available_port()),SENTRI_MODEL="")
        process = subprocess.Popen([sys.executable,"-m","tests.browser_smoke","--serve"],cwd=ROOT,env=env)
        try:
            with httpx.Client(timeout=1,trust_env=False) as client:
                for _ in range(60):
                    try:
                        if client.get(url+"/health").status_code==200:
                            break
                    except httpx.HTTPError:
                        time.sleep(0.15)
                else:
                    raise RuntimeError("Browser test Fleet fixture did not start.")
            for width,height in ((1440,900),(390,844)):
                run = subprocess.run([
                    str(chrome),"--headless","--disable-gpu","--disable-extensions","--no-first-run",
                    "--disable-background-networking",f"--user-data-dir={root / f'chromium-{width}'}",
                    f"--window-size={width},{height}","--virtual-time-budget=18500","--dump-dom",url+"/_smoke",
                ], capture_output=True, encoding="utf-8", errors="replace", timeout=45)
                verdict = next((line for line in run.stdout.splitlines() if 'id="result"' in line), "")
                if "PASS:" not in verdict:
                    raise RuntimeError(f"Browser verification did not finish at {width}px. " + (verdict or run.stderr)[-1200:])
                print(f"{width} × {height}: " + verdict.split("PASS:",1)[1].split("</p>",1)[0].strip())
        finally:
            from sentri.__main__ import stop_tree
            import psutil
            stop_tree(psutil.Process(process.pid))
            process.wait(timeout=5)


if __name__=="__main__":
    main()

