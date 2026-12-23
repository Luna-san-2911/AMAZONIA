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

let plans = [], receipts = [], selectedTask = "", lastData = "";
function element(tag, text, style) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (style) node.className = style;
  return node;
}

function optionsFor(id, entries, describe) {
  const select = get(id);
  const previous = select.value;
  select.replaceChildren(...entries.map(r => new Option(describe(r), r.id)));
  if (entries.some(r => r.id === previous)) select.value = previous;
  select.disabled = !entries.length;
  if (!entries.length) select.add(new Option("No records yet", ""));
}

function inspectReceipt() {
  const row = receipts.find(r => r.id === get("receipt").value);
  const panel = get("proof");
  panel.replaceChildren();
  if (!row) return;
  panel.append(element("strong", label(row.action) + " / " + label(row.verification)),
    element("p", row.session + " · " + stamp(row.observed_at)),
    element("code", "/work " + row.id));
  const artifact = row.artifact;
  if (artifact) {
    panel.append(element("p", [artifact.format, artifact.raster_width && artifact.raster_width + " × " + artifact.raster_height,
      artifact.page && "Page " + artifact.page + " of " + artifact.pages].filter(Boolean).join(" · ")));
  }
  for (const item of row.viewports || []) {
    panel.append(element("p", item.width + " px · " + (item.passed ? "Passed" : "Failed")),
      element("code", item.sha256 || "No screenshot digest"));
  }
  for (const hash of [artifact?.sha256, row.source_revision, row.evidence_digest])
    if (hash) panel.append(element("code", hash));
}

function renderPlan() {
  const plan = plans.find(r => r.id === get("batch").value);
  const flow = get("flow"), detail = get("inspector"), bar = get("progress");
  const focus = flow.contains(document.activeElement);
  flow.replaceChildren();
  detail.replaceChildren();
  bar.hidden = !plan;
  if (!plan) {
    get("plan-summary").textContent = "Run an approved investigation in chat to see its tasks here.";
    return;
  }
  const steps = plan.steps;
  bar.max = steps.length;
  bar.value = steps.filter(s => s.status === "completed").length;
  get("plan-summary").textContent = [label(plan.status), bar.value + " of " + steps.length + " completed",
    plan.parallel + " parallel slots", plan.max_worker_seconds && plan.max_worker_seconds + " worker-seconds approved"]
    .filter(Boolean).join(" · ");
  const current = steps.find(s => s.id === selectedTask) || steps.find(s => s.status === "running") || steps[0];
  selectedTask = current.id;
  function choose(id) {
    selectedTask = id;
    renderPlan();
    flow.querySelector('[aria-pressed="true"]').focus();
  }
  const remaining = new Set(steps.map(s => s.id));
  let level = 1;
  while (remaining.size) {
    const ready = steps.filter(s => remaining.has(s.id) && s.depends_on.every(id => !remaining.has(id)));
    if (!ready.length) break;
    const group = element("div", "", "stage");
    group.append(element("small", "STAGE " + level++));
    for (const task of ready) {
      remaining.delete(task.id);
      const button = element("button", "", "task");
      button.setAttribute("aria-pressed", String(task === current));
      button.dataset.status = task.status;
      button.append(element("strong", task.id), element("span", label(task.status)));
      if (task.depends_on.length) button.append(element("small", "After " + task.depends_on.join(", ")));
      button.onclick = () => choose(task.id);
      group.append(button);
    }
    flow.append(group);
  }
  if (focus) flow.querySelector('[aria-pressed="true"]')?.focus();
  detail.append(element("small", "TASK DETAILS"), element("h3", current.id),
    element("p", [label(current.role), label(current.status), current.seconds + " s limit"].join(" · ")));
  if (current.blocked_by.length) detail.append(element("p", "Blocked by " + current.blocked_by.join(", "), "warning"));
  for (const id of current.depends_on) {
    const link = element("button", "← " + id, "dependency");
    link.onclick = () => choose(id);
    detail.append(link);
  }
  detail.append(element("p", "Recorded " + stamp(plan.observed_at)));
  if (plan.status === "paused") detail.append(element("code", "/resume-investigation " + plan.id));
  for (const [title, hash] of [["Patch", current.patch_sha256], ["Test receipt", current.receipt],
      ...current.sources.map(r => ["Source line " + r.line, r.sha256])]) {
    if (hash) detail.append(element("small", title), element("code", hash));
  }
  const open = element("button", "Inspect evidence →");
  open.onclick = () => {
    get("receipt").value = plan.id;
    inspectReceipt();
    document.querySelector('[data-view="evidence"]').click();
    get("receipt").focus();
  };
  detail.append(open);
}

function workspace(state) {
  const signature = JSON.stringify([state.workspace, state.outcomes]);
  if (signature === lastData) return;
  lastData = signature;
  plans = state.workspace;
  receipts = state.outcomes.map(row => ({...plans.find(p => p.id === row.id), ...row}));
  for (const plan of plans) {
    if (!receipts.some(row => row.id === plan.id)) receipts.push({...plan, action: "investigation"});
  }
  const previous = get("batch").value;
  optionsFor("batch", plans, p => p.project + " · " + p.session + " · " + p.id.slice(-8));
  if (previous !== get("batch").value) selectedTask = "";
  optionsFor("receipt", receipts, r => label(r.action) + " · " + r.id.slice(-8));
  renderPlan();
  inspectReceipt();
}
get("batch").onchange = () => { selectedTask = ""; renderPlan(); };
get("receipt").onchange = inspectReceipt;

let projectPlans = [], projectTask = "", lastProjectPlans = "";
function artifactButton(plan, task, index, panel) {
  const button = element("button", "Inspect artifact " + (index + 1), "dependency");
  const route = "/api/task-artifact/" +
    [plan.project, task.id, plan.revision, index].map(encodeURIComponent).join("/");
  button.onclick = async () => {
    button.disabled = true;
    panel.textContent = "Loading checked artifact";
    try {
      const evidence = await request(route);
      const note = element("input", "");
      note.maxLength = 600;
      const field = element("label", "Review note (optional)");
      field.append(note);
      const status = element("p", evidence.review
        ? "Review " + evidence.review.status + " (" + label(evidence.review.finding) + ")" : "");
      status.setAttribute("role", "status");
      const save = async finding => {
        flagged.disabled = reviewed.disabled = true;
        try {
          await request(route, {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({binding: evidence.binding, finding, note: note.value})});
          status.textContent = "Finding saved for the handoff.";
        } catch {
          status.textContent = "Review could not be saved. Reopen current evidence.";
        } finally {
          flagged.disabled = reviewed.disabled = false;
        }
      };
      const flagged = element("button", "Flag for follow-up", "dependency");
      const reviewed = element("button", "Record reviewed", "dependency");
      flagged.onclick = () => save("needs_followup");
      reviewed.onclick = () => save("reviewed");
      if (evidence.review?.status === "current" && evidence.review.sha256 === evidence.sha256) {
        note.value = evidence.review.note;
      }
      panel.replaceChildren(element("p", evidence.path), element("pre", evidence.text),
        element("p", "SHA-256 " + evidence.sha256), field, flagged, reviewed, status);
    } catch {
      panel.textContent = "Artifact unavailable. Refresh the plan and verify the evidence.";
    } finally {
      button.disabled = false;
    }
  };
  return button;
}

function renderProjectPlan() {
  const plan = projectPlans.find(row => row.id === get("project-plan").value);
  const list = get("project-plan-tasks"), detail = get("project-plan-detail");
  const focus = list.contains(document.activeElement) || detail.contains(document.activeElement);
  list.replaceChildren();
  detail.replaceChildren();
  if (!plan || !plan.tasks.length) {
    get("project-plan-summary").textContent = plan?.status === "unavailable"
      ? "Plan unavailable. Check the plan in the terminal."
      : "No saved plan. Use amazonia project-plan to add one.";
    return;
  }
  const complete = plan.tasks.filter(task => task.status === "complete").length;
  get("project-plan-summary").textContent = [
    "Revision " + plan.revision, complete + " of " + plan.tasks.length + " complete",
    plan.ready.length + " ready"
  ].join(" ? ");
  const current = plan.tasks.find(task => task.id === projectTask)
    || plan.tasks.find(task => task.status === "ready") || plan.tasks[0];
  projectTask = current.id;
  function choose(id) {
    projectTask = id;
    renderProjectPlan();
    list.querySelector('[aria-pressed="true"]')?.focus();
  }
  for (const task of plan.tasks) {
    const button = element("button", "", "task");
    button.append(element("strong", task.id), element("span", label(task.status)));
    button.setAttribute("aria-pressed", String(task === current));
    button.dataset.status = task.status;
    button.onclick = () => choose(task.id);
    list.append(button);
  }
  if (focus) list.querySelector('[aria-pressed="true"]')?.focus();
  detail.append(element("h3", current.id), element("p", current.objective),
    element("p", "Evidence: " + label(current.evidence)));
  if (current.blocked_by.length) {
    detail.append(element("p", "Blocked by " + current.blocked_by.join(", "), "warning"));
  }
  for (const id of current.depends_on) {
    const link = element("button", "Inspect prerequisite " + id, "dependency");
    link.onclick = () => choose(id);
    detail.append(link);
  }
  if (current.proposal && ["verified", "unverified"].includes(current.evidence)) {
    const button = element("button", "Inspect candidate diff", "dependency");
    const preview = element("div", "");
    button.onclick = async () => {
      button.disabled = true;
      preview.textContent = "Loading candidate diff";
      try {
        const route = [plan.project, current.id, plan.revision].map(encodeURIComponent).join("/");
        const evidence = await request("/api/task-diff/" + route);
        preview.replaceChildren(element("p", "Evidence: " + label(evidence.evidence)),
          element("p", evidence.note), element("pre", evidence.diff || "No tracked changes."));
      } catch {
        preview.textContent = "Candidate unavailable. Inspect the receipt in the terminal.";
      } finally {
        button.disabled = false;
      }
    };
    detail.append(button, preview);
  }
  if (current.artifact_count) {
    const panel = element("div", "");
    for (let i = 0; i < current.artifact_count; i++) {
      detail.append(artifactButton(plan, current, i, panel));
    }
    detail.append(panel);
  }
  if (current.proposal) {
    detail.append(element("p", "Open this receipt in the original terminal conversation."),
      element("code", "/work " + current.proposal));
  }
}

function updateProjectPlans(entries) {
  const signature = JSON.stringify(entries);
  if (signature === lastProjectPlans) return;
  lastProjectPlans = signature;
  projectPlans = entries.map(row => ({...row, id: row.project}));
  const previous = get("project-plan").value;
  optionsFor("project-plan", projectPlans, row => row.project);
  if (previous !== get("project-plan").value) projectTask = "";
  renderProjectPlan();
}
get("project-plan").onchange = () => { projectTask = ""; renderProjectPlan(); };

function show(state) {
  workspace(state);
  updateProjectPlans(state.project_plans || []);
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
