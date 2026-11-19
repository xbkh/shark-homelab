"use strict";

/* This adapter is loaded only by the portfolio demo. All mutations are in-memory. */
(() => {
  const catalog = {
    nano: {name: "Nano", cpu: 1, ram: 1, disk: 8},
    standard: {name: "Standard", cpu: 2, ram: 2, disk: 16},
    performance: {name: "Performance", cpu: 4, ram: 4, disk: 32},
  };
  const images = {
    ubuntu: {name: "Ubuntu Server 24.04 LTS", user: "ubuntu", family: "linux", minimum: {cpu: 1, ram: 1, disk: 8}},
    kali: {name: "Kali Linux 2026.3", user: "kali", family: "linux", minimum: {cpu: 2, ram: 2, disk: 30}},
    "windows-server-2025": {name: "Windows Server 2025 (evaluation)", user: "Administrator", family: "windows", minimum: {cpu: 2, ram: 4, disk: 60}},
    "windows-10": {name: "Windows 10 22H2", user: "admin", family: "windows", minimum: {cpu: 2, ram: 4, disk: 64}},
    "windows-11": {name: "Windows 11 25H2", user: "admin", family: "windows", minimum: {cpu: 2, ram: 4, disk: 64}},
  };
  const blueprints = {
    glpi: {name: "GLPI service desk", port: 80, description: "IT ticketing and asset inventory on Nginx, PHP 8.3 and MariaDB. Takes about 5 minutes.", minimum: {cpu: 2, ram: 2, disk: 16}},
    web: {name: "Web server", port: 80, description: "Nginx serving a landing page, ready for your own site. Takes about 2 minutes.", minimum: {cpu: 1, ram: 1, disk: 8}},
    docker: {name: "Docker host", port: null, description: "Docker Engine and Compose, checked with a test container. Takes about 3 minutes.", minimum: {cpu: 2, ram: 2, disk: 16}},
  };
  const quota = {instances: 10, ram: 24, cpu: 16};
  const host = {cores: 8, ram: 30.3, availableRam: 18.4, disk: 457, availableDisk: 368.2};
  const instances = [
    {id: "10000000-0000-4000-8000-000000000001", name: "portfolio-web", os: "ubuntu", backups: [{name: "weekly-clean", size: 1.18, created: "2026-11-13 22:00:04"}], cpu: 2, ram: 2, disk: 16, ip: "192.0.2.21", state: "running", base: 6,
     snapshots: [{name: "clean-install", created: "2026-11-13 09:12:40", state: "running"}]},
    {id: "10000000-0000-4000-8000-000000000002", name: "ops-sandbox", os: "ubuntu", cpu: 1, ram: 1, disk: 8, ip: null, state: "stopped", base: 3, snapshots: []},
    {id: "10000000-0000-4000-8000-000000000003", name: "glpi", os: "ubuntu", blueprint: "glpi", cpu: 2, ram: 2, disk: 16, ip: "192.0.2.22", state: "running", base: 9,
     snapshots: [{name: "before-update", created: "2026-11-14 11:02:05", state: "running"}]},
    {id: "10000000-0000-4000-8000-000000000004", name: "kali-lab", os: "kali", cpu: 2, ram: 2, disk: 30, ip: "192.0.2.23", state: "running", base: 4, snapshots: []},
    {id: "10000000-0000-4000-8000-000000000005", name: "ad-server", os: "windows-server-2025", cpu: 2, ram: 4, disk: 60, ip: "192.0.2.24", state: "running", base: 14,
     snapshots: [{name: "fresh-domain", created: "2026-11-14 15:30:11", state: "shutoff"}]},
    {id: "10000000-0000-4000-8000-000000000006", name: "win11-client", os: "windows-11", cpu: 2, ram: 4, disk: 64, ip: "192.0.2.25", state: "running", base: 11, snapshots: []},
  ];
  instances.forEach((vm) => {
    vm.metrics = vm.state !== "running" ? [] : Array.from({length: 40}, (_, i) => ({cpu: Math.max(1, Math.round((vm.base + Math.sin(i / 4 + vm.base) * vm.base * 0.6 + Math.random() * 4) * 10) / 10), ram: Math.round(vm.ram * 0.35 * 100) / 100}));
  });
  setInterval(() => {
    instances.forEach((vm) => {
      if (vm.state !== "running") { vm.metrics = []; return; }
      const last = vm.metrics.length ? vm.metrics[vm.metrics.length - 1].cpu : vm.base;
      const next = Math.min(95, Math.max(1, last + (vm.base - last) * 0.2 + (Math.random() - 0.5) * vm.base * 0.8));
      vm.metrics.push({cpu: Math.round(next * 10) / 10, ram: Math.round(vm.ram * (0.3 + Math.random() * 0.12) * 100) / 100});
      vm.metrics = vm.metrics.slice(-60);
    });
  }, 4000);
  const labs = [{name: "cyber-lab", subnet: "10.77.11.0/24", gateway: "10.77.11.1", instances: 2, active: true, created: "2026-11-14T16:00:00Z"}];
  instances.find((vm) => vm.name === "kali-lab").network = "cyber-lab";
  instances.find((vm) => vm.name === "ops-sandbox").network = "cyber-lab";
  const scenarioCatalog = {
    "cyber-lab": {name: "Cybersecurity lab", description: "A Kali attacker and a deliberately vulnerable web target, DVWA and OWASP Juice Shop, on their own network. The network is cut off from the Internet once the target is ready. Takes about 8 minutes.", members: [{suffix: "attacker", os: "Kali Linux 2026.3"}, {suffix: "target", os: "Ubuntu Server 24.04 LTS"}]},
    "ad-enterprise": {name: "Active Directory enterprise", description: "A Windows Server 2025 domain controller for lab.local with organisational units, sample users and a Helpdesk group, plus a Windows 10 and a Windows 11 workstation joined to the domain. Takes about 40 minutes.", members: [{suffix: "dc", os: "Windows Server 2025 (evaluation)"}, {suffix: "pc10", os: "Windows 10 22H2"}, {suffix: "pc11", os: "Windows 11 25H2"}]},
  };
  const scenarios = [{id: "30000000-0000-4000-8000-000000000001", name: "acme", kind: "ad-enterprise", status: "ready",
    message: "Domain lab.local ready. Domain controller 192.0.2.24. 2 workstations joined.", members: ["ad-server", "win11-client"], credentials: false}];
  const audit = [
    {ts: "2026-11-14T16:42:09+00:00", event: "login", detail: "Operator signed in from 100.64.0.2"},
    {ts: "2026-11-14T16:40:51+00:00", event: "login_failed", detail: "Wrong access key from 100.64.0.2"},
    {ts: "2026-11-14T09:12:33+00:00", event: "logout", detail: "Operator signed out"},
  ];
  const jobs = [
    {action: "stop", name: "ops-sandbox", status: "succeeded", message: "Guest shut down", updated: new Date(Date.now() - 180000).toISOString()},
    {action: "snapshot", name: "ad-server", status: "succeeded", message: "Operation completed", updated: new Date(Date.now() - 240000).toISOString()},
    {action: "create", name: "portfolio-web", status: "succeeded", message: "Guest running on private NAT", updated: new Date(Date.now() - 360000).toISOString()},
  ];

  function fail(message) {
    throw new Error(message);
  }

  function queue(vm, action, temporaryState, finalState) {
    const job = {id: demoId(), name: vm.name, action, status: "running",
      message: "Simulating the hypervisor operation", updated: new Date().toISOString()};
    vm.state = temporaryState;
    jobs.unshift(job);
    setTimeout(() => {
      if (finalState === "deleted") instances.splice(instances.indexOf(vm), 1);
      else {
        vm.state = finalState;
        vm.ip = ["running", "configuring"].includes(finalState) ? vm.address : null;
      }
      job.status = "succeeded";
      job.message = "Simulated operation completed";
      job.updated = new Date().toISOString();
    }, 1250);
    return {job: job.id, instance: vm.id};
  }

  instances.forEach((vm, index) => { vm.address = `192.0.2.${index + 21}`; });
  const services = [
    ["Nextcloud", "Cloud", true, 21], ["Immich", "Cloud", true, 16],
    ["Backup monitor", "Monitoring", true, 12], ["AdGuard Home", "Network", true, 4],
    ["Sunshine", "Streaming", true, 19], ["Cockpit", "Administration", true, 7],
  ].map(([name, group, up, ms]) => ({name, group, up, ms}));
  const lab = {
    status: {services, host: {cpu: 18}, disks: [
      {name: "NVMe", mounted: true, total: 457 * 2 ** 30, used: 88.8 * 2 ** 30},
    ], containers: [
      {name: "nextcloud-app", state: "running", image: "nextcloud", status: "Up 3 days"},
      {name: "immich-server", state: "running", image: "immich-server", status: "Up 3 days"},
    ], checks: [{level: "ok", text: "All monitored services are reachable."}]},
    backups: {available: true, snapshots: ["2026-11-12", "2026-11-13"], last: {name: "2026-11-13", age_h: 8}},
    vpn: {configured: true, peers: [{name: "Demo operator", ip: "192.0.2.10", connected: true}]},
    history: [8, 11, 22, 17, 13, 10, 42, 30, 25, 12, 20, 18].map((cpu) => ({cpu})),
    notify: {configured: true, server: "https://ntfy.sh", topic: "sha\u2026"},
  };
  let nextAddress = 23;
  let serial = 0;
  const demoId = () => `20000000-0000-4000-8000-${String(++serial).padStart(12, "0")}`;
  function sampleMonitoring() {
    const current = Date.now();
    const minutesAgo = (minutes) => new Date(current - minutes * 60000).toISOString();
    const reading = (detail) => ({ok: true, detail});
    return {
      checked_at: minutesAgo(0),
      checks: {
        "Route locale": reading("demo-wifi"),
        "Passerelle locale": {...reading("192.0.2.1 · 3.4 ms"), latency_ms: 3.4},
        "Signal Wi-Fi": {ok: null, detail: "-61 dBm, 5180 MHz", signal_dbm: -61, frequency_mhz: 5180},
        "DNS externe": reading("DNS resolved · 14 ms"),
        "HTTPS externe": reading("HTTP 200 (93 ms)"),
        "NetBird": reading("Management connected · signaling connected"),
        "Shark Cloud": reading("HTTP 200 (3 ms)"),
        "Nextcloud": reading("HTTP 200 (31 ms)"),
        "Immich": reading("HTTP 200 (47 ms)"),
        "AdGuard Home": reading("HTTP 200 (11 ms)"),
      },
      samples: Array.from({length: 60}, (_, index) => ({
        at: minutesAgo(59 - index),
        router_ms: Number((3.4 + Math.sin(index / 5) * 1.2 + (index === 34 ? 6 : 0)).toFixed(1)),
        wifi_dbm: -61 + Math.round(Math.cos(index / 6) * 2),
      })),
      active: [],
      history: [
        {name: "Nextcloud", started_at: minutesAgo(29), confirmed_at: minutesAgo(28),
          recovered_at: minutesAgo(25), detail: "HTTP 503 (5 ms)"},
        {name: "DNS externe", started_at: minutesAgo(120), confirmed_at: minutesAgo(119),
          recovered_at: minutesAgo(117), detail: "DNS lookup timed out"},
      ],
    };
  }

  function sampleMaintenance() {
    const daysAgo = (days) => new Date(Date.now() - days * 86400000).toISOString();
    const gib = (value) => value * 2 ** 30;
    return {
      checked_at: daysAgo(0), boot_at: daysAgo(4), kernel: "6.8.0-demo",
      reboot: {required: true, packages: ["linux-image-generic"]},
      volumes: [{name: "System", mount: "/", type: "ext4", total: gib(180),
        used: gib(72), available: gib(100), percent: 41.9}],
      disks: [{device: "nvme0n1", model: "Portfolio Demo SSD", passed: true,
        temperature: 36, percentage_used: 6, available_spare: 100, critical_warning: 0, media_errors: 0}],
      updates: {catalog_at: daysAgo(0.2), packages: [
        {name: "demo-crypto-library", installed: "1.4.0", candidate: "1.4.1", security: true},
        {name: "demo-network-utils", installed: "2.8.2", candidate: "2.9.0", security: false},
      ]},
      history: [{at: daysAgo(1), counts: {upgrade: 2}, error: false, packages: [
        {name: "demo-runtime", action: "upgrade", versions: "3.4.1, 3.4.2"},
        {name: "demo-filesystem-tools", action: "upgrade", versions: "1.3.0, 1.3.1"},
      ]}],
    };
  }

  window.sharkDemoRequest = async (path, body) => {
    if (path === "/api/monitoring/status") return sampleMonitoring();
    if (path === "/api/monitoring/run") {
      const {checked_at, checks} = sampleMonitoring();
      return {checked_at, checks};
    }
    if (path === "/api/maintenance/status") return sampleMaintenance();
    if (path === "/api/desktop/status") return {available: true, configured: true};
    if (path === "/api/homelab/notify/test") return {ok: true};
    if (path.startsWith("/api/homelab/containers/") && path.endsWith("/restart")) return {ok: true};
    if (path.startsWith("/api/homelab/containers/")) {
      return {log: "[demo] Container started\n[demo] Health check returned HTTP 200\n"};
    }
    if (path.startsWith("/api/homelab/")) return lab[path.split("/").pop()];
    if (path === "/api/session") return {authenticated: true};
    if (path === "/api/overview") {
      labs.forEach((lab) => { lab.instances = instances.filter((vm) => vm.network === lab.name).length; });
      return JSON.parse(JSON.stringify({instances, jobs, catalog, images, labs, blueprints, scenarios, scenarioCatalog, audit, quota, host}));
    }
    if (path === "/api/instances" && body) {
      const {name, preset, os = "ubuntu", network = "nat", blueprint = null} = body;
      if (blueprint && !blueprints[blueprint]) fail("Choose an application from the catalog.");
      if (blueprint && (os !== "ubuntu" || network !== "nat")) fail("Applications install on Ubuntu with the private NAT network, which has Internet access.");
      const image = images[os];
      if (!image) fail("Choose an operating system from the catalog.");
      const base = catalog[preset];
      const profile = base && Object.fromEntries(["cpu", "ram", "disk"].map((key) => [key, Math.max(base[key], image.minimum[key], blueprint ? blueprints[blueprint].minimum[key] : 0)]));
      if (!/^[a-z][a-z0-9-]{1,28}[a-z0-9]$/.test(name) || !profile) fail("Choose a valid name and size.");
      if (instances.some((vm) => vm.name === name)) fail("That name is already in use.");
      const usage = (field) => instances.reduce((sum, vm) => sum + vm[field], 0);
      if (instances.length >= quota.instances || usage("ram") + profile.ram > quota.ram ||
          usage("cpu") + profile.cpu > quota.cpu) fail("Project quota exceeded.");
      const vm = {...profile, os, network, blueprint, id: demoId(), name, address: `192.0.2.${nextAddress++}`, ip: null, base: 5, metrics: [], snapshots: []};
      instances.unshift(vm);
      const created = queue(vm, "create", "provisioning", blueprint ? "configuring" : "running");
      if (blueprint) {
        setTimeout(() => {
          vm.state = "running";
          jobs.unshift({id: demoId(), name, action: "configure", status: "succeeded", updated: new Date().toISOString(),
            message: `${blueprints[blueprint].name} is ready: http://${vm.address}/`});
        }, 4500);
      }
      return created;
    }
    if (path === "/api/networks" && body) {
      if (!/^[a-z][a-z0-9-]{1,18}[a-z0-9]$/.test(body.name || "")) fail("Use 3–20 lowercase letters, numbers or hyphens. Start with a letter.");
      if (labs.some((lab) => lab.name === body.name)) fail("A lab network with this name already exists.");
      if (labs.length >= 4) fail("At most 4 lab networks. Delete one first.");
      const octet = 11 + labs.length;
      labs.push({name: body.name, subnet: `10.77.${octet}.0/24`, gateway: `10.77.${octet}.1`, instances: 0, active: true, created: new Date().toISOString()});
      return {name: body.name, subnet: `10.77.${octet}.0/24`};
    }
    const labDelete = path.match(/^\/api\/networks\/([a-z0-9-]+)\/delete$/);
    if (labDelete && body) {
      const lab = labs.find((item) => item.name === labDelete[1]);
      if (!lab) fail("Lab network not found.");
      if (instances.some((vm) => vm.network === lab.name)) fail("Delete or move the instances on this network first.");
      labs.splice(labs.indexOf(lab), 1);
      return {};
    }
    if (path === "/api/scenarios" && body) {
      if (!scenarioCatalog[body.kind]) fail("Choose a scenario from the catalog.");
      if (!/^[a-z][a-z0-9-]{1,10}[a-z0-9]$/.test(body.name || "")) fail("Use 3–12 lowercase letters, numbers or hyphens. Start with a letter.");
      if (scenarios.some((item) => item.name === body.name)) fail("This name is already in use.");
      const item = {id: demoId(), name: body.name, kind: body.kind, status: "running", message: "Installing the instances (simulated)", members: [], credentials: false};
      scenarios.unshift(item);
      setTimeout(() => { item.status = "ready"; item.message = "Scenario ready (simulated)."; item.members = scenarioCatalog[body.kind].members.map((m) => `${body.name}-${m.suffix}`); item.credentials = true; }, 5000);
      return {id: item.id};
    }
    const scn = path.match(/^\/api\/scenarios\/([0-9a-f-]{36})\/(delete|credentials)$/);
    if (scn && body) {
      const item = scenarios.find((entry) => entry.id === scn[1]);
      if (!item) fail("Scenario not found.");
      if (scn[2] === "credentials") {
        if (!item.credentials) fail("No credentials are held for this scenario. They are shown once.");
        item.credentials = false;
        return {credentials: item.members.map((name) => ({instance: name, user: "demo", password: "demo-password-not-real"}))};
      }
      scenarios.splice(scenarios.indexOf(item), 1);
      return {};
    }
    const backup = path.match(/^\/api\/instances\/([0-9a-f-]{36})\/(backup|backup-restore|backup-delete)$/);
    if (backup && body) {
      const vm = instances.find((item) => item.id === backup[1]);
      if (!vm || !["stopped", "running"].includes(vm.state)) fail("This instance is busy or unavailable.");
      vm.backups = vm.backups || [];
      const name = body.name;
      if (!/^[a-z][a-z0-9-]{1,28}[a-z0-9]$/.test(name || "")) fail("Use 3–30 lowercase letters, numbers or hyphens for the backup name.");
      const exists = vm.backups.some((item) => item.name === name);
      if (backup[2] === "backup" && exists) fail("A backup with this name already exists.");
      if (backup[2] === "backup" && vm.backups.length >= 3) fail("Keep at most 3 backups per instance. Delete one first.");
      if (backup[2] !== "backup" && !exists) fail("This backup does not exist.");
      if (backup[2] === "backup-restore" && vm.state !== "stopped") fail("Stop the instance before restoring a backup.");
      const job = {id: demoId(), name: vm.name, action: backup[2], status: "running", message: "Simulating the hypervisor operation", updated: new Date().toISOString()};
      jobs.unshift(job);
      setTimeout(() => {
        if (backup[2] === "backup") vm.backups.push({name, size: Math.round(vm.disk * 0.08 * 100) / 100, created: new Date().toISOString().slice(0, 19).replace("T", " ")});
        if (backup[2] === "backup-delete") vm.backups = vm.backups.filter((item) => item.name !== name);
        job.status = "succeeded"; job.message = "Simulated operation completed"; job.updated = new Date().toISOString();
      }, 1500);
      return {job: job.id, instance: vm.id};
    }
    const snap = path.match(/^\/api\/instances\/([0-9a-f-]{36})\/(snapshot|restore|snapshot-delete)$/);
    if (snap && body) {
      const vm = instances.find((item) => item.id === snap[1]);
      if (!vm || !["stopped", "running"].includes(vm.state)) fail("This instance is busy or unavailable.");
      const name = body.snapshot;
      if (!/^[a-z][a-z0-9-]{1,28}[a-z0-9]$/.test(name || "")) fail("Use 3–30 lowercase letters, numbers or hyphens for the snapshot name.");
      const exists = vm.snapshots.some((item) => item.name === name);
      if (snap[2] === "snapshot" && exists) fail("A snapshot with this name already exists.");
      if (snap[2] === "snapshot" && vm.snapshots.length >= 5) fail("Keep at most 5 snapshots per instance. Delete one first.");
      if (snap[2] !== "snapshot" && !exists) fail("This snapshot does not exist.");
      const job = {id: demoId(), name: vm.name, action: snap[2], status: "running", message: "Simulating the hypervisor operation", updated: new Date().toISOString()};
      jobs.unshift(job);
      setTimeout(() => {
        if (snap[2] === "snapshot") vm.snapshots.push({name, created: new Date().toISOString().slice(0, 19).replace("T", " "), state: vm.state === "running" ? "running" : "shutoff"});
        if (snap[2] === "snapshot-delete") vm.snapshots = vm.snapshots.filter((item) => item.name !== name);
        job.status = "succeeded"; job.message = "Simulated operation completed"; job.updated = new Date().toISOString();
      }, 1250);
      return {job: job.id, instance: vm.id};
    }
    const action = path.match(/^\/api\/instances\/([0-9a-f-]{36})\/(start|stop|reboot|delete)$/);
    if (action && body) {
      const vm = instances.find((item) => item.id === action[1]);
      if (!vm || !["stopped", "running"].includes(vm.state)) fail("This instance is busy or unavailable.");
      const transitions = {
        start: ["starting", "running"],
        stop: ["stopping", "stopped"],
        reboot: ["rebooting", "running"],
        delete: ["deleting", "deleted"],
      };
      return queue(vm, action[2], ...transitions[action[2]]);
    }
    return fail("This action is unavailable in the portfolio demo.");
  };
})();
