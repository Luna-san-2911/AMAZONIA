"use strict";

const newKey = location.hash.slice(1);
if (newKey) {
  sessionStorage.setItem("amazonia-hub-key", newKey);
  history.replaceState(null, "", location.pathname);
}
const key = sessionStorage.getItem("amazonia-hub-key") || "";
const get = id => document.getElementById(id);
const label = value => String(value || "unavailable").replaceAll("_", " ");
const moment = seconds => new Date(seconds * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {Authorization: `Bearer ${key}`, ...options.headers},
    cache: "no-store",
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Hub request failed");
  return result;
}

function rows(id, items, describe, empty) {
  const nodes = items.map(item => {
    const [headline, detail] = describe(item);
    const row = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = headline;
    row.append(title);
    if (detail) {
      const secondary = document.createElement("small");
      secondary.textContent = detail;
      row.append(secondary);
    }
    return row;
  });
  if (!nodes.length) {
    const row = document.createElement("li");
    row.className = "empty";
    row.textContent = empty;
    nodes.push(row);
  }
  get(id).replaceChildren(...nodes);
}

const stamp = t => t ? new Date(t * 1000).toLocaleString() : "No observation time";
let posting = false;
let connected = false;
function updateQueue() {
  const choice = get("session").selectedOptions[0];
  get("queue").disabled = !connected || posting || !choice || choice.dataset.pending === "true";
}
get("session").addEventListener("change", updateQueue);
for (const tab of document.querySelectorAll("[data-view]")) {
  tab.addEventListener("click", () => {
    for (const button of document.querySelectorAll("[data-view]"))
      button.setAttribute("aria-pressed", String(button === tab));
    for (const panel of document.querySelectorAll("[data-panel]"))
      panel.hidden = panel.dataset.panel !== tab.dataset.view;
  });
}

function show(state) {
  rows("models", state.models, r => [r.id + " / " + r.model, [
    r.provider, r.probe ? "Tool check " + label(r.probe) + " " + stamp(r.checked_at) : "Tool check unavailable",
    r.context.utilization_pct != null ? r.context.utilization_pct + "% of estimated input budget" : "",
    ...Object.entries(r.usage).map(([k,v]) => label(k) + " " + v)
  ].filter(Boolean).join(" \u00b7 ")], "No session metrics.");
  rows("campaigns", state.campaigns, r => [r.id + " / " + r.project, [
    r.host, label(r.dispatch), r.job && "Job " + r.job, r.state && label(r.state), stamp(r.observed_at),
    r.cpu_minutes_limit != null && "CPU limit " + r.cpu_minutes_limit + " min",
    r.gpu_minutes_limit != null && "GPU limit " + r.gpu_minutes_limit + " min"
  ].filter(Boolean).join(" \u00b7 ")], "No approved campaign dispatches.");
  rows("outcomes", state.outcomes, r => [label(r.action) + " / " + label(r.verification),
    [r.session, r.id, label(r.status), stamp(r.observed_at), r.viewports?.map(v => v.width + "px " + (v.passed ? "passed" : "failed")).join(" / "), r.artifact?.format, r.artifact?.sha256].filter(Boolean).join(" \u00b7 ")],
    "No recorded actions.");
  rows("activity", state.activity, row => [label(row.kind), `${label(row.status)} · ${moment(row.observed_at)}`], "No activity recorded.");
  rows("sessions", state.sessions, row => [row.id, [row.active ? "Open" : "Closed", label(row.task_phase || row.checkpoint_status), row.project_focus, row.steering_pending ? "Message queued" : ""].filter(Boolean).join(" · ")], "No saved conversations.");
  rows("approvals", state.approvals, row => [label(row.action), `${row.session} · ${row.id} · Review in terminal`], "No pending approvals.");
  rows("projects", state.projects, row => [row.id, `${label(row.status)} · ${row.host || "Host unavailable"}`], "No saved Remote projects.");
  rows("ssh_checks", state.ssh_checks, row => [row.alias, `${label(row.status)} · ${label(row.stage)} · ${moment(row.observed_at)}`], "No saved SSH checks.");
  rows("investigations", state.investigations, row => [row.project, [label(row.status), ...Object.entries(row.tasks).map(([name, status]) => `${name}: ${label(status)}`)].join(" · ")], "No investigation batches.");
  const select = get("session");
  const previous = select.value;
  if (!posting && document.activeElement !== select) {
    select.replaceChildren(...state.sessions.map(row => {
      const option = new Option(row.id, row.id, false, row.id === previous);
      option.dataset.pending = String(row.steering_pending);
      return option;
    }));
    if (previous && !state.sessions.some(row => row.id === previous)) select.selectedIndex = -1;
  }
  connected = true;
  updateQueue();
  get("updated").textContent = `Updated ${moment(state.observed_at)} from local Home state.${state.audit_warnings ? " Some activity could not be recorded." : ""}`;
}

async function refresh() {
  try {
    show(await request("/api/state"));
    get("connection").textContent = "Connected";
    get("connection").dataset.online = "true";
  } catch (error) {
    connected = false;
    get("connection").textContent = "Disconnected";
    get("connection").dataset.online = "false";
    get("updated").textContent = error.message;
    get("queue").disabled = true;
  }
  setTimeout(refresh, 3000);
}

get("steer").addEventListener("submit", async event => {
  event.preventDefault();
  if (get("queue").disabled) return;
  posting = true;
  get("session").disabled = get("message").disabled = true;
  get("queue").disabled = true;
  try {
    await request("/api/steer", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session: get("session").value, text: get("message").value})});
    get("session").selectedOptions[0].dataset.pending = "true";
    get("message").value = "";
    get("steer-status").textContent = "Queued. Type /hub-inbox in the conversation to review and send it.";
  } catch (error) {
    get("steer-status").textContent = error.message;
  } finally {
    posting = false;
    get("session").disabled = get("message").disabled = false;
    updateQueue();
  }
});

refresh();
