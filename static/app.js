"use strict";

const $ = (selector) => document.querySelector(selector);
const elements = {
  gate: $("#gate"), sidebar: $("#sidebar"), logout: $("#logout"),
  view: $("#view"), connection: $("#connection"), dialog: $("#dialog"),
  dialogBody: $("#dialog-body"), dialogError: $("#dialog-error"),
  confirm: $("#confirm"),
};
const iconPaths = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  server: '<rect x="3" y="3" width="18" height="7" rx="2"/><rect x="3" y="14" width="18" height="7" rx="2"/><path d="M7 6.5h.01M7 17.5h.01"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Zm9 9-9 5-9-5m18 4-9 5-9-5"/>',
  activity: '<path d="M3 12h5l3-8 4 16 3-8h3"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 10h4v4h-4zm-7-1h3m-3 6h3m12-6h3m-3 6h3M9 3v3m6-3v3M9 18v3m6-3v3"/>',
  memory: '<rect x="3" y="7" width="18" height="9" rx="2"/><path d="M7 10v3m5-3v3m5-3v3M7 16v3m5-3v3m5-3v3"/>',
  storage: '<rect x="3" y="7" width="18" height="11" rx="2"/><path d="M3 13h18m-14 2.5h.01m3 0h.01"/>',
};
const icon = (name) => `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">${iconPaths[name] || ""}</svg>`;
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
}[char]));
const pages = new Set(["overview", "services", "storage", "network", "instances", "scenarios", "labs", "apps", "catalog", "activity", "monitoring", "maintenance", "desktop"]);
const getPage = () => pages.has(location.hash.slice(1)) ? location.hash.slice(1) : "overview";
const state = { data: null, lab: null, labError: "", labUpdating: false, labAt: 0, authenticated: false, refreshing: false, filter: "", handler: null, toastTimer: null };
const badge = (text) => `<span class="badge ${escapeHtml(text)}"><i></i>${escapeHtml(text)}</span>`;
const prettyTime = (time) => new Date(time).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
const createButton = '<button type="button" class="primary" data-create>＋ Create instance</button>';

document.querySelectorAll("[data-icon]").forEach((item) => { item.innerHTML = icon(item.dataset.icon); });

async function request(path, data) {
  if (window.sharkDemoRequest) return window.sharkDemoRequest(path, data);
  const response = await fetch(path, data === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "Request failed.");
    error.status = response.status;
    throw error;
  }
  return result;
}

function setSession(authenticated) {
  state.authenticated = authenticated;
  elements.gate.hidden = authenticated;
  elements.sidebar.hidden = !authenticated;
  elements.logout.hidden = !authenticated;
  elements.view.hidden = !authenticated;
  if (!authenticated) {
    state.data = null;
    state.lab = null;
    state.labError = "";
    state.labAt = 0;
    Object.assign(monitor, {report: null, probe: null, error: "", runError: "", at: 0});
    Object.assign(upkeep, {report: null, error: "", at: 0});
    const remote = $("#remote-console");
    if (remote.open) remote.close();
    elements.view.replaceChildren();
    if (elements.dialog.open) elements.dialog.close();
  }
}

function connection(message) {
  elements.connection.textContent = message;
  elements.connection.hidden = !message;
}

function toast(message) {
  const item = $("#toast");
  item.textContent = message;
  item.hidden = false;
  window.clearTimeout(state.toastTimer);
  state.toastTimer = window.setTimeout(() => { item.hidden = true; }, 4500);
}

async function refresh() {
  if (!state.authenticated || state.refreshing) return;
  state.refreshing = true;
  try {
    const data = await request("/api/overview");
    if (!state.authenticated) return;
    const changed = JSON.stringify(data) !== JSON.stringify(state.data);
    state.data = data;
    connection("");
    if (changed && !["monitoring", "maintenance"].includes(getPage()) && document.activeElement?.id !== "filter") {
      const active = document.activeElement;
      const focusedAction = active?.dataset?.action;
      const focusedId = active?.dataset?.id;
      const restoreCreate = active?.hasAttribute("data-create");
      render();
      if (focusedAction && focusedId) {
        Array.from(elements.view.querySelectorAll("[data-action]")).find(
          (button) => button.dataset.action === focusedAction && button.dataset.id === focusedId
        )?.focus({preventScroll: true});
      } else if (restoreCreate) {
        elements.view.querySelector("[data-create]")?.focus({preventScroll: true});
      }
    }
  } catch (error) {
    if (error.status === 401) setSession(false);
    connection(error.status === 401 ? "Your session expired. Sign in again." :
      "Connection interrupted. Displayed data may be stale. Retrying automatically.");
  } finally {
    state.refreshing = false;
  }
}

function metric(name, value, foot, symbol) {
  return `<article class="metric"><div class="metric-head">${icon(symbol)} ${name}</div>
    <div class="metric-value">${value}</div><small>${foot}</small></article>`;
}

function meter(name, value, max, unit = "") {
  return `<div><div class="meter-head"><span>${name}</span><span>${value} / ${max}${unit}</span></div>
    <progress aria-label="${name}" value="${value}" max="${max}"></progress></div>`;
}

function overview(data) {
  const {instances, host, quota, jobs} = data;
  const running = instances.filter((vm) => vm.state === "running").length;
  const allocatedRam = instances.reduce((sum, vm) => sum + vm.ram, 0);
  const allocatedCpu = instances.reduce((sum, vm) => sum + vm.cpu, 0);
  return `<section class="hero"><div><span class="eyebrow">SHARK-01 / PRIVATE REGION</span>
      <h1>Infrastructure overview</h1><p>Operate your private cloud and home-lab services from one workspace.</p>
    </div>${createButton}</section>
    <div class="metrics section">${metric("Instances", running, `of ${instances.length} managed running`, "server")}
      ${metric("Host CPU", host.cores, "Logical threads", "cpu")}
      ${metric("Available memory", `${host.availableRam} GiB`, `of ${host.ram} GiB on host`, "memory")}
      ${metric("Available storage", `${host.availableDisk} GiB`, `of ${host.disk} GiB on volume`, "storage")}</div>
    ${healthStrip()}
    <div class="columns section"><section class="panel"><div class="panel-title"><h2>Recent operations</h2>
      <a class="text-link" href="#activity">View all ↗</a></div>
      ${jobs.length ? jobList(jobs.slice(0, 4)) : '<p>New operations appear here when you create or manage an instance.</p>'}
    </section><section class="panel"><h2>Project quotas</h2><p>Allocated capacity for managed instances.</p>
      <div class="quota">${meter("Instances", instances.length, quota.instances)}
      ${meter("vCPUs", allocatedCpu, quota.cpu)}${meter("Memory", allocatedRam, quota.ram, " GiB")}</div></section></div>`;
}

function jobList(jobs) {
  return `<ol class="job-list">${jobs.map((job) => `<li><div><span class="job-title">${escapeHtml(job.action)}</span>
    <strong>${escapeHtml(job.name)}</strong></div>${badge(job.status)}
    <small>${escapeHtml(job.message)} · ${escapeHtml(prettyTime(job.updated))}</small></li>`).join("")}</ol>`;
}

function controls(vm) {
  const buttons = [];
  const add = (action, text) => buttons.push(`<button type="button" data-action="${action}" data-id="${vm.id}">${text}</button>`);
  if (vm.state === "running") {
    if (vm.graphics || window.sharkDemoRequest) add("graphics", "noVNC");
    add("serial", "Serial");
    if (vm.ip) add("connect", "SSH");
    add("stop", "Stop");
    add("reboot", "Restart");
  }
  if (vm.state === "stopped") add("start", "Start");
  if (["running", "stopped"].includes(vm.state)) add("snapshots", "Snapshots");
  if (["running", "stopped"].includes(vm.state)) add("backups", "Backups");
  if (!["starting", "stopping", "rebooting", "deleting", "provisioning", "working", "configuring"].includes(vm.state)) add("delete", "Delete");
  return buttons.join("");
}

function loadCell(vm) {
  const samples = vm.metrics;
  if (!Array.isArray(samples) || samples.length < 2) return '<span class="muted">—</span>';
  // Scale to the busiest sample so a quiet guest still shows its shape, with a 20 percent minimum ceiling.
  const ceiling = Math.max(20, ...samples.map((point) => Number(point.cpu) || 0)) * 1.15;
  const points = samples.map((point, index) =>
    `${index / (samples.length - 1) * 120},${27 - Math.min(ceiling, Math.max(0, Number(point.cpu) || 0)) / ceiling * 25}`).join(" ");
  const last = samples[samples.length - 1];
  return `<div class="load"><svg class="mini-spark" viewBox="0 0 120 28" role="img" aria-label="CPU ${last.cpu} percent over the last minute">
    <polyline points="${points}" fill="none" stroke="var(--accent)" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>
    <small>${last.cpu}% CPU · ${last.ram} GiB</small></div>`;
}

function instances(data) {
  const rows = data.instances.map((vm) => `<tr data-instance="${escapeHtml(vm.name)}">
    <td><span class="instance-name">${escapeHtml(vm.name)}</span></td><td>${badge(vm.state)}</td>
    <td><code>${escapeHtml(vm.ip || "—")}</code></td>
    <td>${escapeHtml(imageOf(vm).name)}${vm.network && vm.network !== "nat" ? ` · <span class="lab-tag">lab ${escapeHtml(vm.network)}</span>` : ""}${vm.blueprint ? ` · <span class="lab-tag">${escapeHtml(((state.data.blueprints || {})[vm.blueprint] || {}).name || vm.blueprint)}</span>` : ""}<br>${vm.cpu} vCPU · ${vm.ram} GiB RAM · ${vm.disk} GiB disk</td>
    <td>${loadCell(vm)}</td>
    <td><div class="table-actions">${controls(vm)}</div></td></tr>`).join("");
  return `<div class="line-heading"><div><h1>Instances</h1><p>Ubuntu, Kali and Windows guests attached to the private NAT network.</p></div>${createButton}</div>
    <section class="panel table-panel">${rows ? `<div class="table-toolbar">
      <strong>${data.instances.length} managed</strong><input id="filter" aria-label="Filter instances by name" type="search" placeholder="Filter by name" value="${escapeHtml(state.filter)}"></div>
      <div class="table-scroll"><table class="instance-table"><thead><tr><th>Instance</th><th>State</th><th>Private IP</th><th>Allocation</th><th>Load</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table></div>
      <div id="no-matches" class="empty" hidden>No instance matches this filter.</div>` : `<div class="empty">${icon("server")}
      <strong>No managed instances</strong><span>Create your first instance from Ubuntu, Kali or Windows Server.</span>${createButton}</div>`}</section>`;
}

function filterRows() {
  let total = 0;
  document.querySelectorAll("[data-instance]").forEach((row) => {
    row.hidden = !row.dataset.instance.includes(state.filter.trim().toLowerCase());
    if (!row.hidden) total += 1;
  });
  if ($("#no-matches")) $("#no-matches").hidden = total !== 0;
}

function scenarios(data) {
  const cards = Object.entries(data.scenarioCatalog || {}).map(([key, item]) => `<article class="size-card">
    <h2>${escapeHtml(item.name)}</h2><p>${escapeHtml(item.description)}</p>
    <ul class="snap-list">${item.members.map((member) => `<li>${escapeHtml(member.suffix)} <small>${escapeHtml(member.os)}</small></li>`).join("")}</ul>
    <button type="button" class="primary" data-scenario="${escapeHtml(key)}">Deploy ${escapeHtml(item.name)}</button></article>`).join("");
  const rows = (data.scenarios || []).map((item) => {
    const busy = ["queued", "running", "deleting", "delete-queued"].includes(item.status);
    return `<tr><td><span class="instance-name">${escapeHtml(item.name)}</span><br><small class="muted">${escapeHtml((data.scenarioCatalog?.[item.kind]?.name) || item.kind)}</small></td>
      <td>${badge(item.status === "ready" ? "running" : item.status === "failed" ? "failed" : "provisioning")}</td>
      <td>${escapeHtml(item.message)}<br><small class="muted">${escapeHtml(item.members.join(", "))}</small></td>
      <td><div class="table-actions">${item.credentials ? `<button type="button" data-scenario-credentials="${item.id}">Credentials</button>` : ""}
      ${busy ? "" : `<button type="button" data-scenario-delete="${item.id}" data-name="${escapeHtml(item.name)}">Delete</button>`}</div></td></tr>`;
  }).join("");
  return `<div class="line-heading"><div><h1>Scenarios</h1><p>Several instances deployed and configured together, in one click.</p></div></div>
    <div class="catalog-grid">${cards}</div>
    ${rows ? `<section class="panel table-panel section"><div class="table-scroll"><table class="instance-table"><thead><tr><th>Scenario</th><th>State</th><th>Progress</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table></div></section>` : ""}`;
}

function deployScenario(kind) {
  openDialog(`Deploy ${state.data.scenarioCatalog[kind].name}`, `<p>${escapeHtml(state.data.scenarioCatalog[kind].description)}</p>
    <div class="field"><label for="scenario-name">Scenario name</label><input id="scenario-name" name="name" maxlength="12" pattern="[a-z][a-z0-9\\-]{1,10}[a-z0-9]" placeholder="acme" required autofocus></div>
    <p class="muted">The name prefixes every instance. Passwords are created with the instances and shown once from the Credentials button when it appears.</p>`,
  "Deploy", async (values) => {
    await request("/api/scenarios", {kind, name: values.get("name")});
    return "Scenario queued. Follow its progress on this page.";
  });
}

async function showCredentials(id) {
  try {
    const result = await request(`/api/scenarios/${id}/credentials`, {});
    const rows = result.credentials.map((item) => `<li><strong>${escapeHtml(item.instance)}</strong> · <code>${escapeHtml(item.user || "")}</code> · <code>${escapeHtml(item.password)}</code></li>`).join("");
    openDialog("Scenario credentials", `<p>These console passwords are shown once. SSH uses your key.</p><ul class="snap-list">${rows || "<li>No passwords were created.</li>"}</ul>`);
  } catch (error) {
    openDialog("Credentials", `<p>${escapeHtml(error.message)}</p>`);
  }
}

function apps(data) {
  const cards = Object.entries(data.blueprints || {}).map(([key, app]) => `<article class="size-card">
    <h2>${escapeHtml(app.name)}</h2><p>${escapeHtml(app.description)}</p><div class="specs">
    <div><strong>${app.minimum.cpu}</strong><small>vCPU</small></div><div><strong>${app.minimum.ram} GiB</strong><small>Memory</small></div>
    <div><strong>${app.minimum.disk} GiB</strong><small>Disk</small></div></div>
    <button type="button" class="primary" data-app="${escapeHtml(key)}">Deploy ${escapeHtml(app.name)}</button></article>`).join("");
  return `<div class="line-heading"><div><h1>Apps</h1><p>One click creates an Ubuntu instance and configures it with Ansible. Applications need the private NAT network for downloads.</p></div></div>
    <div class="catalog-grid">${cards}</div>`;
}

function labs(data) {
  const rows = (data.labs || []).map((lab) => `<tr>
    <td><span class="instance-name">${escapeHtml(lab.name)}</span></td><td><code>${escapeHtml(lab.subnet)}</code></td>
    <td>${lab.instances} instance${lab.instances === 1 ? "" : "s"}</td><td>${badge(lab.active ? "running" : "stopped")}</td>
    <td><div class="table-actions"><button type="button" data-lab-delete="${escapeHtml(lab.name)}">Delete</button></div></td></tr>`).join("");
  const create = '<button type="button" class="primary" data-lab-create>＋ Create lab network</button>';
  return `<div class="line-heading"><div><h1>Lab networks</h1><p>Isolated networks for security exercises. Guests talk to each other and to the Sharkoon gateway, and nothing else.</p></div>${create}</div>
    <section class="panel table-panel">${rows ? `<div class="table-scroll"><table class="instance-table"><thead><tr><th>Network</th><th>Subnet</th><th>Attached</th><th>State</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table></div>` :
    `<div class="empty">${icon("lock")}<strong>No lab networks</strong><span>Create one, then choose it when you create a Kali attacker and its targets. Guests on a lab network have no Internet access.</span>${create}</div>`}</section>
    <section class="panel section"><h2>How a lab works</h2><ul class="job-list">
      <li>The network has no route to the Internet or to your home network, so a vulnerable guest cannot reach anything outside it.</li>
      <li>You reach each guest through the portal consoles, or with <code>ssh -J shark user@10.77.x.y</code> from the TUF.</li>
      <li>Delete a lab network only after deleting its instances. Snapshots let you reset a target between exercises.</li></ul></section>`;
}

function createLab() {
  openDialog("Create lab network", `<p>An isolated network with its own private subnet and DHCP. Guests on it have no Internet access.</p>
    <div class="field"><label for="lab-name">Network name</label><input id="lab-name" name="name" maxlength="20" pattern="[a-z][a-z0-9\\-]{1,18}[a-z0-9]" placeholder="cyber-lab" required autofocus></div>`,
  "Create network", async (values) => {
    const result = await request("/api/networks", {name: values.get("name")});
    location.hash = "#labs";
    return `Network created: ${result.subnet}`;
  });
}

function deleteLab(name) {
  openDialog(`Delete ${name}?`, "<p>The network is removed. Delete its instances first.</p>", "Delete", async () => {
    await request(`/api/networks/${name}/delete`, {});
  }, true);
}

function catalog(data) {
  return `<div class="line-heading"><div><h1>Image &amp; sizes</h1><p>Ubuntu Server 24.04 LTS, Kali Linux and Windows Server 2025 · SSH public key access</p></div></div>
    <div class="catalog-grid">${Object.entries(data.catalog).map(([key, size]) => `<article class="size-card">
      <span class="eyebrow">COMPUTE PROFILE</span><h2>${escapeHtml(size.name)}</h2><div class="specs">
      <div><strong>${size.cpu}</strong><small>vCPU</small></div><div><strong>${size.ram} GiB</strong><small>Memory</small></div>
      <div><strong>${size.disk} GiB</strong><small>Disk</small></div></div>
      <button type="button" class="primary" data-create="${key}">Choose ${escapeHtml(size.name)}</button></article>`).join("")}</div>`;
}

function activity(data) {
  return `<div class="line-heading"><div><h1>Operations</h1><p>Provisioning and lifecycle history for this workspace.</p></div></div>
    <section class="panel">${data.jobs.length ? jobList(data.jobs) : '<p>No operations recorded.</p>'}</section>
    <section class="panel section"><h2>Security events</h2>${(data.audit || []).length ? `<ul class="job-list">${data.audit.map((item) =>
      `<li><div><strong>${escapeHtml(item.event.replace("_", " "))}</strong><span>${escapeHtml(item.detail)}</span><span>${escapeHtml(item.ts)}</span></div></li>`).join("")}</ul>` : "<p>No events recorded.</p>"}</section>`;
}

async function refreshLab() {
  if (!state.authenticated || ["monitoring", "maintenance"].includes(getPage()) || state.labUpdating || Date.now() - state.labAt < 15000) return;
  state.labUpdating = true;
  state.labAt = Date.now();
  const pages = ["overview", "services", "storage", "network"];
  try {
    const results = await Promise.allSettled(["status", "backups", "vpn", "history", "notify"].map(
      (resource) => request("/api/homelab/" + resource)
    ));
    if (!state.authenticated) return;
    const [status, backups, vpn, history, notify] = results.map((result) => result.status === "fulfilled" ? result.value : null);
    state.lab = {status, backups, vpn, history, notify};
    state.labError = status ? "" : "Live home-lab metrics are unavailable. Compute operations are still available.";
  } finally {
    state.labUpdating = false;
    if (state.authenticated && pages.includes(getPage()) && !elements.view.contains(document.activeElement)) render();
  }
}

function healthStrip() {
  const lab = state.lab?.status;
  if (!lab) return state.labError ? `<div class="banner section">${escapeHtml(state.labError)}</div>` : "";
  const online = lab.services.filter((service) => service.up).length;
  const checks = Array.isArray(lab.checks) ? lab.checks : [];
  const warn = checks.filter((check) => check.level !== "ok").length;
  const finalAlert = warn ? `${warn} active checks` : "No active alerts";
  return `<section class="health-strip section"><div><strong>Home-lab health</strong><p>${online} of ${lab.services.length} services reachable · ${finalAlert}</p></div>
      <a class="text-link" href="#services">Inspect services ↗</a></section>`;
}

function serviceLink(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? escapeHtml(url.href) : "";
  } catch {
    return "";
  }
}

function sparkline(values) {
  if (!Array.isArray(values) || values.length < 2) return "<p>Waiting for samples.</p>";
  const sample = values.slice(-80);
  const points = sample.map((point, index) => `${index / (sample.length - 1) * 300},${60 - Math.min(100, Math.max(0, Number(point.cpu) || 0)) * 0.55}`);
  return `<svg class="sparkline" viewBox="0 0 300 60" role="img" aria-label="Recent CPU usage, zero to one hundred percent">
      <path d="M0 59H300 M0 32H300 M0 5H300" stroke="#363841" fill="none"/>
      <polyline points="${points.join(" ")}" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}

function unavailable(message) {
  return `<section class="panel"><p>${escapeHtml(message)}</p></section>`;
}

function services() {
  const header = '<div class="line-heading"><div><h1>Services</h1><p>Availability checks, container inventory and host metrics.</p></div></div>';
  const data = state.lab?.status;
  if (!data) return header + unavailable(state.labError || "Loading home-lab services…");
  const checks = data.checks || [];
  return header + `<div class="columns">
    <section class="panel"><div class="panel-title"><h2>Service availability</h2></div><ul class="job-list">
    ${data.services.map((service) => `<li><div><strong>${escapeHtml(service.name)}</strong> ${badge(service.up ? "running" : "error")}</div>
    ${serviceLink(service.link) ? `<a class="text-link" href="${serviceLink(service.link)}" target="_blank" rel="noopener noreferrer">Open ↗</a>` : "—"}
    <small>${escapeHtml(service.group)} · ${service.up ? escapeHtml(service.ms) + " ms" : "Probe failed"}</small></li>`).join("")}</ul></section>
    <div><section class="panel"><h2>CPU history</h2><p>Host usage · ${escapeHtml(data.host?.cpu ?? "—")}% now</p>
    ${sparkline(state.lab.history)}</section><section class="panel section"><h2>Active checks</h2><ul class="job-list">
    ${checks.map((check) => `<li><span>${escapeHtml(check.text)}</span>${badge(check.level === "ok" ? "succeeded" : "error")}</li>`).join("")}</ul></section></div></div>
    <section class="panel section"><h2>Containers</h2><div class="table-scroll"><table><thead><tr><th>Name</th><th>State</th><th>Image</th><th>Status</th><th>Actions</th></tr></thead><tbody>
    ${(data.containers || []).map((c) => `<tr><td>${escapeHtml(c.name)}</td><td>${badge(c.state)}</td><td><code>${escapeHtml(c.image)}</code></td><td>${escapeHtml(c.status)}</td><td><div class="table-actions"><button type="button" data-logs="${escapeHtml(c.name)}">Logs</button>${/^shark|dockerproxy/.test(c.name) ? "" : `<button type="button" data-restart="${escapeHtml(c.name)}">Restart</button>`}</div></td></tr>`).join("")}
    </tbody></table></div></section>
    <section class="panel section"><h2>Alerts</h2>${notifyPanel()}</section>`;
}

function notifyPanel() {
  const notify = state.lab?.notify;
  if (!notify) return "<p>Notification status is unavailable.</p>";
  return notify.configured ?
    `<p>Push alerts go to the ntfy topic <code>${escapeHtml(notify.topic)}</code> on ${escapeHtml(notify.server)}. A problem that lasts two checks sends a notification, and so does its resolution.</p>
    <div class="table-actions"><button type="button" data-notify-test>Send a test notification</button></div>` :
    "<p>Push alerts are not configured. Add an ntfy topic to enable them.</p>";
}

function desktop() {
  return `<div class="line-heading"><div><h1>Desktop</h1><p>The desktop of the Sharkoon itself, in your browser.</p></div></div>
    <section class="panel"><h2>Remote desktop</h2>
    <p>Open the server's graphical session to use its applications, change settings or watch a game stream, without leaving the console. The connection goes through the same private session as the virtual machine consoles and the server's desktop sharing service is reachable only from the server itself.</p>
    <div class="table-actions"><button type="button" class="primary" data-desktop-open id="desktop-open" disabled>Open desktop</button><span id="desktop-state" class="muted">Checking the desktop sharing service…</span></div></section>`;
}

async function updateDesktop() {
  const label = $("#desktop-state");
  const open = $("#desktop-open");
  if (!label || !open) return;
  try {
    const status = await request("/api/desktop/status");
    if (!$("#desktop-state")) return;
    open.disabled = !(status.available && status.configured);
    label.textContent = status.available ? (status.configured ? "Desktop sharing is running." : "Desktop sharing runs, but no password is configured on the server.") :
      "Desktop sharing is not running on the server.";
  } catch (error) {
    if ($("#desktop-state")) label.textContent = "The desktop status could not be read.";
  }
}

function storage() {
  const header = '<div class="line-heading"><div><h1>Storage &amp; backups</h1><p>Mounted disks and the last recorded TUF backup.</p></div></div>';
  if (!state.lab) return header + unavailable("Loading storage details…");
  const disks = state.lab.status?.disks;
  const backup = state.lab.backups;
  const gib = (bytes) => (Number(bytes) / 2 ** 30).toFixed(1);
  return header + `<div class="columns">
    <section class="panel"><h2>Disks</h2><div class="quota">${disks ?
      disks.map((disk) => disk.mounted ?
        meter(escapeHtml(disk.name), gib(disk.used), gib(disk.total), " GiB") :
        `<p>${escapeHtml(disk.name)} · Unmounted</p>`).join("") : "<p>Disk inventory unavailable.</p>"}</div></section>
    <section class="panel"><h2>Backup snapshots</h2>
      <p>${backup?.available ?
        (backup.last ? `Last completed: ${escapeHtml(backup.last.name)} · ${escapeHtml(backup.last.age_h)} hours ago` : "No completed snapshot was reported.") :
        "Backup inventory unavailable."}</p>
      ${backup?.in_progress ? `<p class="section">Partial backup: ${gib(backup.in_progress.size)} GiB · ${escapeHtml(backup.in_progress.age_h)} hours since last change</p>` : ""}
      <ul class="job-list">${(backup?.snapshots || []).map((item) => `<li><span>${escapeHtml(item)}</span>${badge("succeeded")}</li>`).join("")}</ul>
    </section></div>`;
}

function network() {
  const header = '<div class="line-heading"><div><h1>Private network</h1><p>NetBird access and VM network topology.</p></div></div>';
  const vpn = state.lab?.vpn;
  const instanceRows = (state.data?.instances || []).filter((vm) => vm.ip);
  return header + `<div class="columns"><section class="panel"><h2>NetBird peers</h2>${
    vpn?.configured && !vpn.error && vpn.peers?.length ? `<ul class="job-list">${vpn.peers.map((peer) =>
      `<li><strong>${escapeHtml(peer.name)}</strong>${badge(peer.connected ? "running" : "stopped")}<small>${escapeHtml(peer.ip)}</small></li>`).join("")}</ul>` :
      `<p>${escapeHtml(vpn?.error ? "Peer data could not be loaded." : "No peer inventory is available. A NetBird API token is required for this view.")}</p>`}
    </section><section class="panel"><h2>Compute NAT</h2><p>Guests use libvirt DHCP. Browser consoles connect to the hypervisor independently of the guest IP.</p>
    <ul class="job-list">${instanceRows.map((vm) => `<li><strong>${escapeHtml(vm.name)}</strong><code>${escapeHtml(vm.ip)}</code></li>`).join("")}</ul>
    </section></div>`;
}

const monitoringNames = {
  "Route locale": "Network route",
  "Passerelle locale": "Router",
  "Signal Wi-Fi": "Wi-Fi signal",
  "DNS externe": "DNS resolution",
  "HTTPS externe": "External HTTPS",
  "NetBird": "NetBird",
  "Shark Cloud": "Shark Cloud",
  "Nextcloud": "Nextcloud",
  "Immich": "Immich",
  "AdGuard Home": "AdGuard Home",
};
const networkChecks = ["Route locale", "Passerelle locale", "Signal Wi-Fi", "DNS externe", "HTTPS externe", "NetBird"];
const applicationChecks = ["Shark Cloud", "Nextcloud", "Immich", "AdGuard Home"];
const monitor = {report: null, probe: null, loading: false, running: false, error: "", runError: "", period: "all", at: 0};

function monitorDetail(detail) {
  const translations = [
    ["Pas de réponse HTTP", "No HTTP response"],
    ["Aucune route IPv4 par défaut", "No default IPv4 route"],
    ["Passerelle IPv4 indisponible", "No IPv4 router available"],
    ["ne répond pas au ping", "did not respond to ping"],
    ["Sonde suspendue pendant l’échec DNS", "Skipped while DNS is unavailable"],
    ["Adresse NetBird indisponible", "No NetBird address"],
    ["non résolu", "could not be resolved"],
    ["résolu", "resolved"],
    ["Coordination", "Management"],
    ["signalisation", "signaling"],
    ["connectée", "connected"],
    ["indisponible", "unavailable"],
  ];
  return translations.reduce((value, [from, to]) => value.replaceAll(from, to), detail || "Awaiting a reading");
}

function updateMonitoring() {
  if (!state.authenticated || getPage() !== "monitoring") return;
  const focusedId = document.activeElement?.id;
  render();
  if (focusedId === "run-diagnostics" || focusedId === "incident-filter") {
    document.getElementById(focusedId)?.focus({preventScroll: true});
  }
}

async function refreshMonitoring() {
  if (!state.authenticated || getPage() !== "monitoring" || monitor.loading ||
      Date.now() - monitor.at < 25000) return;
  monitor.loading = true;
  monitor.at = Date.now();
  try {
    const report = await request("/api/monitoring/status");
    if (!state.authenticated) return;
    monitor.report = report;
    monitor.error = "";
  } catch (error) {
    if (error.status === 401) setSession(false);
    monitor.error = error.message;
  } finally {
    monitor.loading = false;
    updateMonitoring();
  }
}

async function runDiagnostics() {
  if (monitor.running) return;
  monitor.running = true;
  monitor.runError = "";
  updateMonitoring();
  try {
    const probe = await request("/api/monitoring/run", {});
    if (!state.authenticated) return;
    monitor.probe = probe;
  } catch (error) {
    if (error.status === 401) setSession(false);
    monitor.runError = error.message;
  } finally {
    monitor.running = false;
    updateMonitoring();
    document.getElementById("run-diagnostics")?.focus({preventScroll: true});
  }
}

function monitorBadge(label, tone) {
  return `<span class="badge ${tone}"><i></i>${label}</span>`;
}

function checkRows(names, checks, stale) {
  return names.map((name) => {
    const value = checks[name];
    let status = monitorBadge("Unknown", "");
    if (value && !stale) {
      if (value.ok === true) status = monitorBadge("Reachable", "running");
      if (value.ok === false) status = monitorBadge("Failed", "failed");
      if (Number.isFinite(value.signal_dbm)) status = monitorBadge("Measured", "succeeded");
    }
    return `<li><div><strong>${monitoringNames[name]}</strong><small>${escapeHtml(monitorDetail(value?.detail))}</small></div>${status}</li>`;
  }).join("");
}

function monitorTrend(samples, key, title, unit) {
  const hourAgo = Date.now() - 3600000;
  const recent = samples.filter((point) => Date.parse(point.at) >= hourAgo);
  const values = recent.map((point) => point[key]).filter(Number.isFinite);
  if (values.length < 2) return `<div><h3>${title}</h3><p>Waiting for two readings.</p></div>`;
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  let penDown = false;
  const path = recent.map((point) => {
    if (!Number.isFinite(point[key])) {
      penDown = false;
      return "";
    }
    const x = (Date.parse(point.at) - hourAgo) / 3600000 * 300;
    const y = maximum === minimum ? 23 : 42 - (point[key] - minimum) / (maximum - minimum) * 36;
    const command = penDown ? "L" : "M";
    penDown = true;
    return `${command}${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");
  return `<div><h3>${title}</h3>
    <svg class="monitor-trend" viewBox="0 0 300 48" preserveAspectRatio="none" role="img" aria-label="${title}, ${minimum} to ${maximum} ${unit} over the last hour">
      <path class="trend-grid" d="M0 5H300 M0 23H300 M0 43H300"/>
      <path class="trend-line" d="${path}"/>
    </svg><small>${minimum} to ${maximum} ${unit}</small></div>`;
}

function incidentDuration(start, end) {
  const seconds = Math.max(0, Math.floor((Date.parse(end) - Date.parse(start)) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

function incidentTimeline(report) {
  const incidents = [...(monitor.period === "resolved" ? [] : report.active || []),
    ...(monitor.period === "active" ? [] : report.history || [])];
  return `<section class="panel section monitor-incidents" aria-labelledby="incidents-heading">
    <div class="panel-title"><h2 id="incidents-heading">Incidents</h2>
      <label class="monitor-filter">Show
        <select id="incident-filter">
          <option value="all" ${monitor.period === "all" ? "selected" : ""}>All incidents</option>
          <option value="active" ${monitor.period === "active" ? "selected" : ""}>Active</option>
          <option value="resolved" ${monitor.period === "resolved" ? "selected" : ""}>Resolved</option>
        </select>
      </label>
    </div>
    ${incidents.length ? `<ol class="incident-list">${incidents.map((event) => {
      const start = event.started_at || event.confirmed_at;
      const end = event.recovered_at || report.checked_at;
      return `<li><div class="incident-summary"><strong>${escapeHtml(monitoringNames[event.name] || event.name)}</strong>
        ${event.recovered_at ? monitorBadge("Resolved", "succeeded") : monitorBadge("Active", "failed")}</div>
        <p>${escapeHtml(monitorDetail(event.detail))}</p>
        <small>${escapeHtml(prettyTime(start))}${event.recovered_at ? ` → ${escapeHtml(prettyTime(end))}` : ""}
          · ${escapeHtml(incidentDuration(start, end))}</small></li>`;
    }).join("")}</ol>` : "<p>No recorded incidents match this view.</p>"}
  </section>`;
}

function monitoring() {
  const report = monitor.report;
  const probe = monitor.probe;
  const header = `<div class="line-heading monitor-heading"><div><h1>Status &amp; incidents</h1>
    <p>Sharkoon connectivity and service availability.</p></div>
    <button class="primary" id="run-diagnostics" type="button" aria-disabled="${monitor.running}">
      ${icon("activity")} ${monitor.running ? "Running…" : "Run diagnostics"}</button></div>`;
  const status = `<div role="status" class="monitor-feedback">${escapeHtml(monitor.running ? "Checking from the Sharkoon…" : monitor.runError ||
    (probe ? `Diagnostics completed at ${prettyTime(probe.checked_at)}.` : ""))}</div>`;
  if (!report?.checked_at && !probe) return header + status + unavailable(monitor.error || "Waiting for the first scheduled reading…");

  const displayed = probe && Date.parse(probe.checked_at) >= (Date.parse(report?.checked_at) || 0) ? probe : report;
  const readings = displayed.checks || {};
  const stale = Date.now() - Date.parse(displayed.checked_at) > 150000;
  const signal = readings["Signal Wi-Fi"];
  const router = readings["Passerelle locale"];
  const active = report?.active || [];
  const problems = Object.values(readings).filter((value) => value.ok === false).length;
  return header + status + `<div class="monitor-current">
    <div>${stale ? monitorBadge("Stale", "working") : problems ? monitorBadge("Checks failed", "failed") : monitorBadge("Reachable", "running")}
      <span>${displayed === probe ? "On-demand check" : "Scheduled check"} · ${escapeHtml(prettyTime(displayed.checked_at))}</span></div>
    <span>${active.length} active ${active.length === 1 ? "incident" : "incidents"}</span>
  </div>
  ${monitor.error ? `<div class="banner">${escapeHtml(monitor.error)} Last saved results shown.</div>` : ""}
  <div class="metrics section monitor-metrics">
    ${metric("Wi-Fi signal", Number.isFinite(signal?.signal_dbm) ? `${signal.signal_dbm} dBm` : "—",
      Number.isFinite(signal?.frequency_mhz) ? `${(signal.frequency_mhz / 1000).toFixed(2)} GHz` : "No wireless reading", "activity")}
    ${metric("Router latency", Number.isFinite(router?.latency_ms) ? `${router.latency_ms} ms` : "—", "Round trip from Sharkoon", "activity")}
  </div>
  <div class="columns section monitor-columns">
    <section class="panel"><h2>Connectivity</h2><ul class="monitor-checks">${checkRows(networkChecks, readings, stale)}</ul></section>
    <section class="panel"><h2>Services</h2><ul class="monitor-checks">${checkRows(applicationChecks, readings, stale)}</ul>
      <a class="text-link" href="#services">All services ↗</a></section>
  </div>
  <section class="panel section"><div class="panel-title"><h2>Last hour</h2></div>
    <div class="monitor-trends">${monitorTrend(report?.samples || [], "router_ms", "Router latency", "ms")}
      ${monitorTrend(report?.samples || [], "wifi_dbm", "Wi-Fi signal", "dBm")}</div>
  </section>
  ${incidentTimeline(report || {})}`;
}

const upkeep = {report: null, error: "", loading: false, at: 0};

async function refreshMaintenance() {
  if (!state.authenticated || getPage() !== "maintenance" || upkeep.loading ||
      Date.now() - upkeep.at < 30000) return;
  upkeep.loading = true;
  upkeep.at = Date.now();
  try {
    const report = await request("/api/maintenance/status");
    if (state.authenticated) {
      upkeep.report = report;
      upkeep.error = "";
    }
  } catch (error) {
    if (error.status === 401) setSession(false);
    upkeep.error = error.message;
  } finally {
    upkeep.loading = false;
    if (state.authenticated && getPage() === "maintenance") {
      const open = [...elements.view.querySelectorAll("details[open]")].map((row) => row.id);
      const focus = document.activeElement?.id;
      render();
      for (const id of open) document.getElementById(id)?.setAttribute("open", "");
      if (focus) document.getElementById(focus)?.focus({preventScroll: true});
    }
  }
}

function asGiB(bytes) {
  return `${(bytes / 1073741824).toFixed(1)} GiB`;
}

function volumeRow(volume) {
  const pct = Number(volume.percent) || 0;
  const tone = pct >= 90 ? "failed" : pct >= 80 ? "working" : "running";
  const status = pct >= 90 ? "Nearly full" : pct >= 80 ? "Review space" : "Available";
  return `<li><div class="upkeep-row"><div><strong>${escapeHtml(volume.name)}</strong>
      <small>${escapeHtml(volume.mount)} · ${escapeHtml(volume.type)}</small></div>
    ${monitorBadge(status, tone)}</div>
    <div class="upkeep-row upkeep-caption"><span>${asGiB(volume.available)} available</span><span>${pct}% used</span></div>
    <progress value="${pct}" max="100" aria-label="${escapeHtml(volume.name)} disk usage">${pct}%</progress>
    <small>${asGiB(volume.used)} used · ${asGiB(volume.total)} total</small></li>`;
}

function nvmeCard(disk) {
  const error = disk.passed === false || disk.critical_warning > 0;
  const status = error ? monitorBadge("SMART warning", "failed") :
    disk.passed === true ? monitorBadge("SMART passed", "succeeded") : monitorBadge("Unavailable", "");
  const present = (value, unit = "") => Number.isFinite(value) ? `${value}${unit}` : "—";
  return `<section class="upkeep-disk"><div class="upkeep-row"><div>
    <strong>${escapeHtml(disk.model || disk.device)}</strong><small>${escapeHtml(disk.device)}</small></div>${status}</div>
    <dl class="upkeep-specs">
      <div><dt>Temperature</dt><dd>${present(disk.temperature, " °C")}</dd></div>
      <div><dt>Estimated endurance used</dt><dd>${present(disk.percentage_used, "%")}</dd></div>
      <div><dt>Available spare</dt><dd>${present(disk.available_spare, "%")}</dd></div>
      <div><dt>Recorded media errors</dt><dd>${present(disk.media_errors)}</dd></div>
    </dl></section>`;
}

function packageList(updates) {
  const packages = updates?.packages;
  const securityCount = packages?.filter((item) => item.security).length || 0;
  const aged = !updates?.catalog_at || Date.now() - Date.parse(updates.catalog_at) > 172800000;
  const refreshedAt = updates?.catalog_at ? prettyTime(updates.catalog_at) : "";
  return `<section class="panel section">
    <div class="panel-title"><h2>System updates</h2>${aged ? monitorBadge("Catalog freshness limited", "working") : ""}</div>
    <p>${refreshedAt ? `Ubuntu package catalog refreshed ${escapeHtml(refreshedAt)}.` : "The package catalog refresh date is unavailable."}</p>
    ${!Array.isArray(packages) ? "<p>Package status is unavailable.</p>" :
      packages.length === 0 ? "<p>No updates listed in the current catalog.</p>" :
      `<details id="upkeep-packages" class="upkeep-details">
       <summary id="upkeep-packages-toggle">${packages.length} available · ${securityCount} security</summary>
       <ul class="upkeep-packages">${packages.map((item) => `<li>
         <div class="upkeep-row"><strong>${escapeHtml(item.name)}</strong>
           ${item.security ? monitorBadge("Security", "working") : ""}</div>
         <small>${escapeHtml(item.installed)} → ${escapeHtml(item.candidate)}</small>
       </li>`).join("")}</ul>
      </details>`}
   </section>`;
}

function maintenanceHistory(history) {
  return `<section class="panel section"><h2>Package history</h2>
    ${history.length ? history.map((entry, index) => {
      const counts = Object.entries(entry.counts || {}).map(([name, count]) => `${count} ${name}${count === 1 ? "" : "s"}`).join(" · ");
      return `<details id="upkeep-history-${index}" class="upkeep-details">
        <summary id="upkeep-history-toggle-${index}">${escapeHtml(prettyTime(entry.at))}
          <small>${escapeHtml(counts)}${entry.error ? " · reported errors" : ""}</small>
        </summary>
        <ul class="upkeep-packages">${entry.packages.map((item) => `<li>
          <div class="upkeep-row"><strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(item.action)}</small></div>
          <small>${escapeHtml(item.versions)}</small>
        </li>`).join("")}</ul></details>`;
    }).join("") : "<p>No completed package changes in the available logs.</p>"}
  </section>`;
}

function maintenance() {
  const report = upkeep.report;
  const heading = '<div class="line-heading"><div><h1>Maintenance</h1><p>Storage, disk health and Ubuntu updates on the Sharkoon.</p></div></div>';
  if (!report) return heading + unavailable(upkeep.error || "Loading the maintenance report…");
  const stale = Date.now() - Date.parse(report.checked_at) > 2100000;
  const packages = report.reboot.packages;
  const reboot = report.reboot.required ? `<div class="banner upkeep-reboot" role="status"><div>
      <strong>Restart required by Ubuntu</strong>
      ${packages.length ? `<p>${packages.map(escapeHtml).join(", ")}</p>` : ""}</div>
      ${monitorBadge("Restart required", "working")}</div>` : "";
  return heading + `<div class="monitor-current"><div>${stale ? monitorBadge("Stale report", "working") : monitorBadge("Report available", "running")}
    <span>Checked ${escapeHtml(prettyTime(report.checked_at))}</span></div>
    <span>Last boot ${escapeHtml(prettyTime(report.boot_at))} · Kernel ${escapeHtml(report.kernel)}</span></div>
    ${upkeep.error ? `<div class="banner">${escapeHtml(upkeep.error)} Last saved report shown.</div>` : ""}
    ${reboot}
    <div class="columns monitor-columns">
      <section class="panel"><h2>Storage capacity</h2>
        ${report.volumes.length ? `<ul class="upkeep-volumes">${report.volumes.map(volumeRow).join("")}</ul>` : "<p>No mounted volumes available.</p>"}</section>
      <section class="panel"><h2>NVMe health</h2>
        ${report.disks.length ? report.disks.map(nvmeCard).join("") : "<p>No NVMe disk readings available.</p>"}</section>
    </div>
    ${packageList(report.updates)}
    ${maintenanceHistory(report.history || [])}`;
}

function render() {
  const page = getPage();
  document.querySelectorAll("[data-page]").forEach((item) => {
    if (item.dataset.page === page) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  });
  elements.view.innerHTML = page === "monitoring" ? monitoring() : page === "maintenance" ? maintenance() : page === "desktop" ? desktop() : state.data ? ({overview, services, storage, network, instances, scenarios, labs, apps, catalog, activity})[page](state.data) :
    '<section class="panel"><p>Connecting to the hypervisor…</p></section>';
  filterRows();
  if (page === "monitoring") refreshMonitoring();
  else if (page === "maintenance") refreshMaintenance();
  else refreshLab();
  if (page === "desktop") updateDesktop();
}

function openDialog(title, html, confirm, handler, destructive = false) {
  $("#dialog-title").textContent = title;
  elements.dialogBody.innerHTML = html;
  elements.dialogError.textContent = "";
  elements.confirm.textContent = confirm || "";
  elements.confirm.hidden = !confirm;
  elements.confirm.classList.toggle("danger", destructive);
  $("#cancel").textContent = confirm ? "Cancel" : "Done";
  state.handler = handler;
  elements.dialog.showModal();
}

const FALLBACK_IMAGES = {ubuntu: {name: "Ubuntu Server 24.04 LTS", user: "ubuntu", family: "linux"}};
const images = () => state.data?.images || FALLBACK_IMAGES;
const imageOf = (vm) => images()[vm.os || "ubuntu"] || {name: "Guest", user: "ubuntu", family: "linux"};

function create(preset, app) {
  const options = Object.entries(state.data.catalog).map(([key, size]) =>
    `<option value="${key}" ${key === (preset || "standard") ? "selected" : ""}>${escapeHtml(size.name)} · ${size.cpu} vCPU · ${size.ram} GiB RAM · ${size.disk} GiB disk</option>`).join("");
  const osOptions = Object.entries(images()).map(([key, image]) =>
    `<option value="${key}">${escapeHtml(image.name)}</option>`).join("");
  const appOptions = Object.entries(state.data.blueprints || {}).map(([key, item]) =>
    `<option value="${escapeHtml(key)}">${escapeHtml(item.name)}</option>`).join("");
  openDialog("Create instance", `<p>The guest joins the private NAT network. Windows setup runs unattended and takes about 20 minutes. Its size is raised to at least 2 vCPU, 4 GiB RAM and 60 GiB disk.</p>
    <div class="field"><label for="os">Operating system</label><select id="os" name="os">${osOptions}</select></div>
    <div class="field"><label for="network">Network</label><select id="network" name="network"><option value="nat">Private NAT · Internet access</option>${(state.data.labs || []).map((lab) => `<option value="${escapeHtml(lab.name)}">Isolated lab · ${escapeHtml(lab.name)}</option>`).join("")}</select></div>
    ${appOptions ? `<div class="field"><label for="app">Application</label><select id="app" name="blueprint"><option value="">None · empty server</option>${appOptions}</select></div>
    <p class="muted">An application installs on Ubuntu with the private NAT network, then the instance shows Configuring until it is ready.</p>` : ""}
    <div class="field"><label for="instance-name">Instance name</label><input id="instance-name" name="name" maxlength="30" pattern="[a-z][a-z0-9\\-]{1,28}[a-z0-9]" placeholder="example-web" required autofocus></div>
    <div class="field"><label for="preset">Size</label><select id="preset" name="preset">${options}</select></div>`,
  "Create instance", async (values) => {
    const result = await request("/api/instances", Object.fromEntries(values));
    location.hash = "#instances";
    return result.consolePassword ? {consolePassword: result.consolePassword, user: result.user} : null;
  });
  const appField = $("#app");
  if (appField) {
    const sync = () => { if (appField.value) { $("#os").value = "ubuntu"; $("#network").value = "nat"; } };
    appField.addEventListener("change", sync);
    if (app) { appField.value = app; sync(); }
  }
}

function action(vm, operation) {
  if (operation === "graphics" || operation === "serial") {
    document.dispatchEvent(new CustomEvent("shark-console", {detail: {vm, mode: operation}}));
    return;
  }
  if (operation === "connect") {
    const command = `ssh -J shark ${imageOf(vm).user}@${vm.ip}`;
    if (window.sharkDemoRequest) {
      openDialog("Example SSH connection", `<p>This is a simulated instance. A private guest on the live deployment uses an SSH jump host.</p><div class="command"><code>${escapeHtml(command)}</code></div>`);
      return;
    }
    openDialog("Connect over SSH", `<p>Run this on the TUF with the authorized SSH key. The guest address is private and the Sharkoon acts as the jump host.</p>
      <div class="command"><code>${escapeHtml(command)}</code></div>
      <p>Wait for cloud-init if the instance has just booted. Verify the host key before accepting it.</p>`,
    navigator.clipboard ? "Copy command" : "", navigator.clipboard ? async () => {
      await navigator.clipboard.writeText(command);
      return "Command copied.";
    } : null);
    return;
  }
  if (operation === "snapshots") {
    const snaps = vm.snapshots || [];
    const list = snaps.length ? `<ul class="snap-list">${snaps.map((snap) =>
      `<li><strong>${escapeHtml(snap.name)}</strong> <small>${escapeHtml(snap.created)} · ${escapeHtml(snap.state)}</small></li>`).join("")}</ul>`
      : "<p>No snapshots yet.</p>";
    const options = snaps.map((snap) => `<option value="${escapeHtml(snap.name)}">${escapeHtml(snap.name)}</option>`).join("");
    openDialog(`Snapshots / ${vm.name}`, `${list}
      <div class="field"><label for="snap-mode">Action</label><select id="snap-mode" name="mode"><option value="create">Create a snapshot</option>${snaps.length ? '<option value="restore">Restore the selected snapshot</option><option value="delete">Delete the selected snapshot</option>' : ""}</select></div>
      <div class="field"><label for="snap-name">New snapshot name</label><input id="snap-name" name="name" maxlength="30" placeholder="before-update"></div>
      ${snaps.length ? `<div class="field"><label for="snap-existing">Existing snapshot</label><select id="snap-existing" name="existing">${options}</select></div>` : ""}
      <p>A snapshot of a running guest saves its memory and disk, and restoring it replaces the current state. Keep at most five per instance. Windows 11 guests with a virtual TPM may refuse snapshots.</p>`,
    "Apply", async (values) => {
      const mode = values.get("mode");
      const name = mode === "create" ? values.get("name") : values.get("existing");
      await request(`/api/instances/${vm.id}/${{create: "snapshot", restore: "restore", delete: "snapshot-delete"}[mode]}`, {snapshot: name});
    });
    return;
  }
  if (operation === "backups") {
    const items = vm.backups || [];
    const list = items.length ? `<ul class="snap-list">${items.map((item) =>
      `<li><strong>${escapeHtml(item.name)}</strong> <small>${escapeHtml(item.created)} · ${item.size} GiB</small></li>`).join("")}</ul>`
      : "<p>No backups yet.</p>";
    const options = items.map((item) => `<option value="${escapeHtml(item.name)}">${escapeHtml(item.name)}</option>`).join("");
    openDialog(`Backups / ${vm.name}`, `${list}
      <div class="field"><label for="bk-mode">Action</label><select id="bk-mode" name="mode"><option value="create">Create a backup</option>${items.length ? '<option value="restore">Restore the selected backup</option><option value="delete">Delete the selected backup</option>' : ""}</select></div>
      <div class="field"><label for="bk-name">New backup name</label><input id="bk-name" name="name" maxlength="30" placeholder="before-upgrade"></div>
      ${items.length ? `<div class="field"><label for="bk-existing">Existing backup</label><select id="bk-existing" name="existing">${options}</select></div>` : ""}
      <p>A backup is a full, standalone copy of the disk, made while the guest runs, as if the power was cut. Restoring needs the instance stopped and replaces its disk and snapshots. Backups stay on the Sharkoon disk and are deleted with the instance. Keep at most three.</p>`,
    "Apply", async (values) => {
      const mode = values.get("mode");
      const name = mode === "create" ? values.get("name") : values.get("existing");
      await request(`/api/instances/${vm.id}/${{create: "backup", restore: "backup-restore", delete: "backup-delete"}[mode]}`, {name});
    });
    return;
  }
  const titles = {delete: "Delete", start: "Start", reboot: "Restart", stop: "Stop"};
  const detail = operation === "delete" ? "Its virtual disk and all data on it will be permanently removed." :
    operation === "stop" ? "The guest will receive a shutdown request. Its disk will be retained." :
    "The hypervisor will receive the request.";
  openDialog(`${titles[operation]} ${vm.name}?`, `<p>${detail}</p>`, titles[operation], async () => {
    await request(`/api/instances/${vm.id}/${operation}`, {});
  }, operation === "delete");
}

async function showLogs(name) {
  openDialog(`Logs / ${name}`, '<pre class="container-logs">Loading recent entries…</pre>');
  const output = elements.dialogBody.querySelector("pre");
  try {
    const data = await request("/api/homelab/containers/" + encodeURIComponent(name) + "/logs");
    output.textContent = data.log || "This container has no recorded output.";
  } catch (error) {
    output.textContent = error.message;
  }
}

elements.view.addEventListener("change", (event) => {
  if (event.target.id === "incident-filter") {
    monitor.period = event.target.value;
    updateMonitoring();
  }
});

elements.view.addEventListener("click", (event) => {
  if (event.target.closest("#run-diagnostics")) {
    runDiagnostics();
    return;
  }
  const trigger = event.target.closest("button");
  if (!trigger || !state.data) return;
  if (trigger.dataset.logs) {
    showLogs(trigger.dataset.logs);
    return;
  }
  if (trigger.dataset.restart) {
    const name = trigger.dataset.restart;
    openDialog(`Restart ${name}?`, "<p>The container restarts and its service is unavailable for a moment.</p>", "Restart", async () => {
      await request(`/api/homelab/containers/${encodeURIComponent(name)}/restart`, {});
      state.labAt = 0;
      return `${name} is restarting.`;
    });
    return;
  }
  if (trigger.hasAttribute("data-desktop-open")) {
    document.dispatchEvent(new CustomEvent("shark-console", {detail: {vm: {id: "desktop", name: "Sharkoon desktop"}, mode: "graphics"}}));
    return;
  }
  if (trigger.hasAttribute("data-notify-test")) {
    request("/api/homelab/notify/test", {}).then(() => toast("Test notification sent."), (error) => toast(error.message));
    return;
  }
  if (trigger.hasAttribute("data-create")) create(trigger.dataset.create);
  if (trigger.hasAttribute("data-lab-create")) createLab();
  if (trigger.dataset.app) create(undefined, trigger.dataset.app);
  if (trigger.dataset.scenario) deployScenario(trigger.dataset.scenario);
  if (trigger.dataset.scenarioCredentials) showCredentials(trigger.dataset.scenarioCredentials);
  if (trigger.dataset.scenarioDelete) {
    const id = trigger.dataset.scenarioDelete;
    openDialog(`Delete ${trigger.dataset.name}?`, "<p>Every instance of the scenario and its network are removed.</p>", "Delete", async () => {
      await request(`/api/scenarios/${id}/delete`, {});
      return "Deleting the scenario.";
    }, true);
  }
  if (trigger.dataset.labDelete) deleteLab(trigger.dataset.labDelete);
  if (trigger.dataset.action) {
    const vm = state.data.instances.find((item) => item.id === trigger.dataset.id);
    if (vm) action(vm, trigger.dataset.action);
  }
});
elements.view.addEventListener("input", (event) => {
  if (event.target.id === "filter") {
    state.filter = event.target.value;
    filterRows();
  }
});
elements.view.addEventListener("focusout", (event) => {
  if (event.target.id === "filter") {
    setTimeout(() => {
      if (!elements.view.contains(document.activeElement) && state.authenticated) render();
    }, 0);
  }
});
$("#cancel").addEventListener("click", () => elements.dialog.close());
$("#dismiss").addEventListener("click", () => elements.dialog.close());
$("#operation-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.handler) return;
  elements.confirm.disabled = true;
  elements.dialogError.textContent = "";
  try {
    const message = await state.handler(new FormData(event.target));
    elements.dialog.close();
    toast(typeof message === "string" ? message : "Operation queued. Track progress in Operations.");
    if (message?.consolePassword) {
      openDialog("Save the guest console password", `<p>Sign in as <code>${escapeHtml(message.user || "ubuntu")}</code> from noVNC${message.user === "Administrator" ? "" : " or Serial"}. This password is shown once. SSH still requires your key.</p>
        <div class="command"><code>${escapeHtml(message.consolePassword)}</code></div>`);
    }
    await refresh();
    render();
  } catch (error) {
    elements.dialogError.textContent = error.message;
  } finally {
    elements.confirm.disabled = false;
  }
});

$("#login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("#password");
  const button = event.target.querySelector("button");
  button.disabled = true;
  $("#login-error").textContent = "";
  try {
    await request("/api/session", {password: input.value});
    input.value = "";
    setSession(true);
    render();
    await refresh();
  } catch (error) {
    $("#login-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
elements.logout.addEventListener("click", async () => {
  try {
    await request("/api/logout", {});
    setSession(false);
    connection("");
  } catch (error) {
    if (error.status === 401) setSession(false);
    else connection(error.message);
  }
});

window.addEventListener("hashchange", () => { if (state.authenticated) render(); });
window.setInterval(refresh, 4000);
window.setInterval(refreshLab, 16000);
window.setInterval(refreshMonitoring, 30000);
window.setInterval(refreshMaintenance, 60000);
document.body.classList.toggle("demo-mode", Boolean(window.sharkDemoRequest));
request("/api/session").then(async (session) => {
  setSession(session.authenticated);
  if (session.authenticated) {
    render();
    await refresh();
  }
}).catch(() => connection("The control plane is currently unavailable."));

// Offline-ready shell and installable app. Service workers need a secure context, so this is best effort.
if ("serviceWorker" in navigator && !window.sharkDemoRequest) {
  window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}
