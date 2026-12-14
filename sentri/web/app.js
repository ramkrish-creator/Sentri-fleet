const $ = (id) => document.getElementById(id);
let state = { fleet: null, edge: null, selected: null, loading: false, caseKey: null, detailKey: null };

function node(tag, value, className) {
  const element = document.createElement(tag);
  if (value !== undefined) element.textContent = value;
  if (className) element.className = className;
  return element;
}

const human = (value) => String(value ?? "").replaceAll("_", " ");
const time = (value) => value ? new Date(value).toLocaleTimeString() : "Waiting for data";
const display = (value, unit = "") => value === null || value === undefined ? "—" : value.toLocaleString() + unit;
function short(id) { return id.slice(0, 10); }
function badge(label, tone) { return node("span", label, "badge " + tone); }

async function api(path, options = {}) {
  const request = { cache: "no-store", ...options };
  if (request.method === "POST") request.headers = { "Content-Type": "application/json", "X-Sentri-Request": "1" };
  const response = await fetch(path, request);
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(typeof body.detail === "string" ? body.detail : "Request did not complete.");
    error.code = response.status;
    throw error;
  }
  return body;
}

function post(path, data) { return api(path, { method: "POST", body: JSON.stringify(data) }); }

let noticeTimer;
function notice(message, error = false) {
  clearTimeout(noticeTimer);
  $("notice").textContent = message;
  $("notice").className = error ? "notice error" : "notice";
  $("notice").hidden = false;
  noticeTimer = setTimeout(() => { $("notice").hidden = true; }, 7500);
}

function renderMetrics(fleet, edge) {
  const metrics = [
    ["Open cases", (fleet.counts.open ?? 0) + (fleet.counts.acknowledged ?? 0), fleet.duplicates + " duplicate deliveries suppressed"],
    ["Queued evidence", edge?.queued, edge?.oldest_pending ? "Oldest at " + time(edge.oldest_pending) : "Local signed outbox"],
    ["Window P95", display(edge?.window_p95_ms, " ms"), edge ? edge.samples + " recent windows" : "Edge unavailable"],
    ["Observation rate", display(edge?.observations_per_second, "/s"), edge ? display(edge.cpu_percent, "% CPU") + " · " + display(edge.rss_mb, " MB RSS") : "Edge unavailable"],
  ];
  $("metrics").replaceChildren(...metrics.map(([title, value, context]) => {
    const card = node("div", undefined, "metric");
    card.append(node("span", title), node("strong", value ?? "—"), node("span", context));
    return card;
  }));
}

function renderVehicles(fleet, edge) {
  $("vehicles").replaceChildren(...fleet.vehicles.map((vehicle) => {
    const activity = edge?.last?.[vehicle.id];
    const row = node("div", undefined, "row");
    const description = node("span");
    description.append(node("strong", vehicle.id), node("small", vehicle.route + " · " + vehicle.open + " active cases"));
    if (vehicle.telemetry) {
      description.append(node("small", (fleet.fresh ? "Fleet sample" : "Last fleet sample") + " · "
        + vehicle.telemetry.rate + " obs/s · " + vehicle.telemetry.median_us + " μs median"));
    }
    if (activity) description.append(node("small", "Edge: " + human(activity.reason) + " at " + time(activity.at) + (activity.saved ? "" : " · unsaved")));
    const statuses = node("span");
    statuses.append(badge(fleet.fresh ? human(fleet.coverage) + " coverage" : "Visibility stale", fleet.fresh && fleet.coverage === "full" ? "good" : "warn"));
    if (vehicle.hold) statuses.append(badge("Analytics feed held", "warn"));
    row.append(description, statuses);
    return row;
  }));
}

function renderCases() {
  const fleet = state.fleet;
  if (!fleet) return;
  const vehicle = $("vehicle-filter").value, status = $("status-filter").value, severity = $("severity-filter").value;
  const list = fleet.cases.filter((row) => (!vehicle || row.vehicle === vehicle) && (!status || row.status === status)
    && (!severity || row.decision.severity === severity));
  const key = JSON.stringify([list.map(c => [c.id, c.revision]), state.selected]);
  $("case-count").textContent = list.length + " shown";
  if (key !== state.caseKey) {
    state.caseKey = key;
    $("cases").replaceChildren(...(list.length ? list.map((row) => {
      const entry = node("button", undefined, "row" + (state.selected === row.id ? " selected" : ""));
      entry.type = "button";
      entry.setAttribute("aria-pressed", String(state.selected === row.id));
      const copy = node("span");
      copy.append(node("strong", row.vehicle + " · " + human(row.decision.outcome)),
        node("small", row.reason_text + " · " + human(row.status) + " · " + time(row.event_at)));
      entry.append(copy, badge(row.decision.severity, row.decision.severity === "high" ? "high" : "warn"));
      entry.addEventListener("click", () => { state.selected = row.id; renderCases(); });
      return entry;
    }) : [node("p", "No cases match these filters.", "empty")]));
  }
  renderDetail(fleet.cases.find(row => row.id === state.selected), fleet);
}

function renderDetail(row, fleet) {
  const vehicle = fleet.vehicles.find(vehicle => vehicle.id === row?.vehicle);
  const key = JSON.stringify([row?.id, row?.revision, row?.summary, vehicle?.hold,
    fleet.audit.filter(a => a.case_id === row?.id).slice(0,5).map(a => a.id)]);
  if (key === state.detailKey) return;
  state.detailKey = key;
  if (!row) { $("detail").replaceChildren(node("p", "Select an incident to inspect the signed evidence.", "empty")); return; }
  const heading = node("h3", row.vehicle + " · " + human(row.decision.outcome));
  const meta = node("p", "Case " + short(row.id) + " · detected " + time(row.event_at) + " · received " + time(row.receipt));
  const flags = node("div", undefined, "actions");
  flags.append(badge("Signature verified", "good"), badge(human(row.decision.coverage) + " coverage", "neutral"), badge(human(row.status), "neutral"));
  const summary = node("section", undefined, "details-item");
  summary.append(node("h3", row.summary.mode === "template" ? "Evidence summary · template" : "Evidence summary · local model assisted"),
    node("p", row.summary.intro));
  const claims = node("ul");
  for (const claim of row.summary.claims) claims.append(node("li", claim.text + " [" + claim.evidence_id + "]"));
  summary.append(claims);
  const details = node("details");
  details.append(node("summary", "Evidence records · " + row.decision.evidence.length));
  for (const item of row.decision.evidence) {
    const block = node("div", undefined, "details-item");
    block.append(node("p", human(item.source) + " · " + item.id), node("code", item.digest));
    details.append(block);
  }
  const actions = node("form");
  const input = node("input");
  input.required = true; input.minLength = 3; input.maxLength = 240; input.placeholder = "Add an operator reason";
  const label = node("label", "Reason for action"); label.append(input); actions.append(label);
  const buttons = node("div", undefined, "actions");
  const choices = [];
  if (row.status === "open") choices.push(["acknowledge", "Acknowledge"]);
  if (row.status === "acknowledged" && vehicle?.hold?.case_id !== row.id) choices.push(["resolve", "Resolve"]);
  if (row.status === "acknowledged" && !vehicle?.hold && ["corroborated", "integrity"].includes(row.decision.outcome)) choices.push(["hold", "Hold analytics copy"]);
  if (vehicle?.hold?.case_id === row.id) choices.push(["release", "Release analytics copy"]);
  for (const [action, label] of choices) {
    const button = node("button", label); button.value = action;
    buttons.append(button);
  }
  const exportLink = node("a", "Export verified evidence", "button");
  exportLink.href = "/api/cases/" + encodeURIComponent(row.id) + "/export";
  buttons.append(exportLink);
  if (!choices.length) label.hidden = true;
  actions.append(buttons);
  actions.addEventListener("submit", async (event) => {
    event.preventDefault();
    await mutate("/api/cases/" + row.id + "/" + event.submitter.value, { reason: input.value, revision: row.revision }, "Operator action recorded.");
  });
  const history = node("div", undefined, "rows compact");
  const activity = fleet.audit.filter(a => a.case_id === row.id).slice(0,5);
  for (const event of activity) history.append(auditRow(event));
  $("detail").replaceChildren(heading, meta, flags, summary, details, actions, history);
}

function auditRow(event) {
  const row = node("div", undefined, "row");
  const copy = node("span");
  copy.append(node("strong", human(event.kind)), node("small", event.actor + (event.case_id ? " · " + short(event.case_id) : "")));
  row.append(copy, node("small", time(event.at)));
  return row;
}

function render() {
  const { fleet, edge } = state;
  if (!fleet) return;
  $("link-status").className = "badge " + (fleet.fresh && edge?.uplink ? "good" : "warn");
  $("link-status").textContent = !edge ? "Edge unavailable" : !edge.uplink ? "Uplink disconnected" : fleet.fresh ? "Fleet receiving" : "Awaiting fleet heartbeat";
  $("last-receipt").textContent = fleet.observed_at ? "Last fleet heartbeat " + time(fleet.observed_at) : "Waiting for fleet heartbeat";
  $("uplink").textContent = edge?.uplink === false ? "Reconnect uplink" : "Disconnect uplink";
  $("uplink").disabled = !edge;
  $("pause").textContent = edge?.paused ? "Resume monitor" : "Pause monitor";
  $("pause").disabled = !edge;
  $("duplicate").disabled = !edge?.uplink || !edge?.acknowledged;
  $("edge-receipt").textContent = edge ? (edge.failure ?? (edge.last_receipt ? human(edge.last_receipt.state) + " · " + short(edge.last_receipt.event_id) : "No delivery receipt yet"))
    + " · " + edge.gaps + " storage gaps · " + edge.dropped + " dropped · policy v" + edge.policy_version : "Edge status unavailable.";
  $("edge-recent").replaceChildren(...(edge?.recent ?? []).map(item => node("p", "#" + item.seq + " · " + item.state + " · " + short(item.event_id))));
  renderMetrics(fleet, edge);
  renderVehicles(fleet, edge);
  renderCases();
  $("audit").replaceChildren(...(fleet.audit.length ? fleet.audit.map(auditRow) : [node("p", "No audit records yet.", "empty")]));
}

async function refresh() {
  if (state.loading) return;
  state.loading = true;
  try {
    const [fleet, edge] = await Promise.all([api("/api/fleet"), api("/api/edge").catch(() => null)]);
    state.fleet = fleet; state.edge = edge;
    $("login").hidden = true; $("workspace").hidden = false;
    render();
  } catch (error) {
    if (error.code === 401) { $("workspace").hidden = true; $("login").hidden = false; $("link-status").textContent = "Local sign-in required"; }
    else { $("link-status").textContent = "Fleet unavailable"; $("link-status").className = "badge warn"; }
  } finally { state.loading = false; }
}

async function mutate(path, data, message) {
  try { await post(path, data); notice(message); await refresh(); }
  catch (error) { notice(error.message, true); }
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try { await post("/api/session", { code: $("code").value.trim() }); $("code").value = ""; $("login-status").textContent = ""; await refresh(); }
  catch (error) { $("login-status").textContent = error.message; }
});
$("scenario-form").addEventListener("submit", event => {
  event.preventDefault();
  mutate("/api/demo/run", { scenario: $("scenario").value, vehicle: $("vehicle").value }, "Scenario scheduled.");
});
$("seed-form").addEventListener("submit", event => {
  event.preventDefault(); mutate("/api/demo/reseed", { seed: Number($("seed").value) }, "Seed set.");
});
$("uplink").addEventListener("click", () => mutate("/api/demo/link", { online: !state.edge?.uplink }, "Uplink state updated."));
$("pause").addEventListener("click", () => mutate("/api/demo/pause", {}, "Monitor state updated."));
$("duplicate").addEventListener("click", () => mutate("/api/demo/duplicate", {}, "Signed envelope resubmitted."));
for (const filter of ["vehicle-filter", "status-filter", "severity-filter"]) $(filter).addEventListener("change", renderCases);
refresh();
setInterval(refresh, 1100);

