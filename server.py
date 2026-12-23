#!/usr/bin/env python3
"""Private, single-operator cloud control plane."""

from collections import deque
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit
import uuid

from compute import Compute
from scenarios import CATALOG as SCENARIO_CATALOG, Scenarios, VALID_NAME as VALID_SCENARIO


BASE = Path(__file__).resolve().parent
PRESETS = {
    "nano": {"name": "Nano", "cpu": 1, "ram": 1, "disk": 8},
    "standard": {"name": "Standard", "cpu": 2, "ram": 2, "disk": 16},
    "performance": {"name": "Performance", "cpu": 4, "ram": 4, "disk": 32},
}
# Operating systems the portal can provision. "minimum" raises a chosen size when the guest
# needs more than the preset offers.
OS_CATALOG = {
    "ubuntu": {"name": "Ubuntu Server 24.04 LTS", "user": "ubuntu", "family": "linux",
               "minimum": {"cpu": 1, "ram": 1, "disk": 8}},
    "kali": {"name": "Kali Linux 2026.3", "user": "kali", "family": "linux",
             "minimum": {"cpu": 2, "ram": 2, "disk": 30}},
    "windows-server-2025": {"name": "Windows Server 2025 (evaluation)", "user": "Administrator",
                            "family": "windows", "minimum": {"cpu": 2, "ram": 4, "disk": 60}},
    "windows-10": {"name": "Windows 10 22H2", "user": "admin",
                   "family": "windows", "minimum": {"cpu": 2, "ram": 4, "disk": 64}},
    "windows-11": {"name": "Windows 11 25H2", "user": "admin",
                   "family": "windows", "minimum": {"cpu": 2, "ram": 4, "disk": 64}},
}
# One-click applications: Ubuntu guests configured by a bundled Ansible playbook.
BLUEPRINTS = {
    "glpi": {"name": "GLPI service desk", "playbook": "glpi.yml", "port": 80,
             "description": "IT ticketing and asset inventory on Nginx, PHP 8.3 and MariaDB. Takes about 5 minutes.",
             "hint": "Sign in as glpi. Read the password with: ssh -J shark ubuntu@{ip} 'sudo cat /root/.glpi-admin-password'",
             "minimum": {"cpu": 2, "ram": 2, "disk": 16}},
    "web": {"name": "Web server", "playbook": "web.yml", "port": 80,
            "description": "Nginx serving a landing page, ready for your own site. Takes about 2 minutes.",
            "hint": "Edit /var/www/html over SSH.", "minimum": {"cpu": 1, "ram": 1, "disk": 8}},
    "docker": {"name": "Docker host", "playbook": "docker.yml", "port": None,
               "description": "Docker Engine and Compose, checked with a test container. Takes about 3 minutes.",
               "hint": "The ubuntu user can run docker without sudo after the next login.",
               "minimum": {"cpu": 2, "ram": 2, "disk": 16}},
}
BLUEPRINTS["vulnweb"] = {
    "name": "Vulnerable web lab", "playbook": "vulnweb.yml", "port": 8080,
    "description": "DVWA on port 8080 and OWASP Juice Shop on port 3000, in Docker. For security exercises only.",
    "hint": "DVWA login is admin and password. Keep this instance off networks you care about.",
    "minimum": {"cpu": 2, "ram": 2, "disk": 16}}
ACTIVE = ("queued", "running")
VALID_NAME = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")
MAX_INSTANCES = 10
MAX_RAM = 24
MAX_CPU = 16
MAX_LABS = 4
VALID_LAB = re.compile(r"[a-z][a-z0-9-]{1,18}[a-z0-9]")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class APIError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


class Cloud:
    def __init__(self, db, compute):
        self.db_path = Path(db)
        self.compute = compute
        self.windows_passwords = {}
        self.launch_options = {}
        self.scenarios = Scenarios(self)
        self.metrics = {}
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS instances (
                    id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                    preset TEXT NOT NULL, cpu INTEGER NOT NULL, ram INTEGER NOT NULL,
                    disk INTEGER NOT NULL, created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS console_credentials (
                    vm_id TEXT PRIMARY KEY, password_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS networks (
                    name TEXT PRIMARY KEY, octet INTEGER UNIQUE NOT NULL, created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scenarios (
                    id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
                    status TEXT NOT NULL, message TEXT NOT NULL, created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, vm_id TEXT NOT NULL, name TEXT NOT NULL,
                    action TEXT NOT NULL, status TEXT NOT NULL,
                    message TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL
                );
            """)
            if "arg" not in [row[1] for row in db.execute("PRAGMA table_info(jobs)")]:
                db.execute("ALTER TABLE jobs ADD COLUMN arg TEXT")
            if "internet" not in [row[1] for row in db.execute("PRAGMA table_info(networks)")]:
                db.execute("ALTER TABLE networks ADD COLUMN internet INTEGER NOT NULL DEFAULT 0")
            if "scenario" not in [row[1] for row in db.execute("PRAGMA table_info(instances)")]:
                db.execute("ALTER TABLE instances ADD COLUMN scenario TEXT")
            db.execute("UPDATE scenarios SET status='failed', message='Controller restarted during the scenario. Delete it and deploy again.' "
                       "WHERE status IN ('queued','running','deleting','delete-queued')")
            if "blueprint" not in [row[1] for row in db.execute("PRAGMA table_info(instances)")]:
                db.execute("ALTER TABLE instances ADD COLUMN blueprint TEXT")
            if "network" not in [row[1] for row in db.execute("PRAGMA table_info(instances)")]:
                db.execute("ALTER TABLE instances ADD COLUMN network TEXT NOT NULL DEFAULT 'nat'")
            if "os" not in [row[1] for row in db.execute("PRAGMA table_info(instances)")]:
                db.execute("ALTER TABLE instances ADD COLUMN os TEXT NOT NULL DEFAULT 'ubuntu'")
            db.execute(
                "UPDATE jobs SET status='failed', message=?, updated=? WHERE status='running'",
                ("Controller restarted during operation. Inspect the instance before retrying.", now()),
            )

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.db_path, timeout=10)) as connection:
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection

    def submit(self, action, name=None, preset=None, vm_id=None, os_name="ubuntu", arg=None, network="nat", blueprint=None, scenario=None, options=None):
        console_password = None
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if action == "create":
                if not isinstance(name, str) or not VALID_NAME.fullmatch(name):
                    raise APIError(400, "Use 3–30 lowercase letters, numbers or hyphens. Start with a letter.")
                if not isinstance(preset, str) or preset not in PRESETS:
                    raise APIError(400, "Choose an instance size from the catalog.")
                if not isinstance(os_name, str) or os_name not in OS_CATALOG:
                    raise APIError(400, "Choose an operating system from the catalog.")
                image = OS_CATALOG[os_name]
                if network != "nat" and not (
                        isinstance(network, str) and
                        db.execute("SELECT 1 FROM networks WHERE name=?", (network,)).fetchone()):
                    raise APIError(400, "Choose a network from the list.")
                if blueprint is not None:
                    if blueprint not in BLUEPRINTS:
                        raise APIError(400, "Choose an application from the catalog.")
                    online = network == "nat" or bool(db.execute(
                        "SELECT internet FROM networks WHERE name=?", (network,)).fetchone() and db.execute(
                        "SELECT internet FROM networks WHERE name=?", (network,)).fetchone()[0])
                    if os_name != "ubuntu" or not online:
                        raise APIError(400, "Applications install on Ubuntu with a network that has Internet access.")
                floors = [image["minimum"]] + ([BLUEPRINTS[blueprint]["minimum"]] if blueprint else [])
                size = {key: max([PRESETS[preset][key]] + [floor[key] for floor in floors]) for key in ("cpu", "ram", "disk")}
                count, ram, cpu = db.execute(
                    "SELECT count(*), coalesce(sum(ram),0), coalesce(sum(cpu),0) FROM instances"
                ).fetchone()
                if count >= MAX_INSTANCES or ram + size["ram"] > MAX_RAM or cpu + size["cpu"] > MAX_CPU:
                    raise APIError(409, "Project quota exceeded. Remove an instance or choose a smaller size.")
                host = self.compute.host()
                if host["availableRam"] < size["ram"] + 2:
                    raise APIError(409, "The host needs at least 2 GiB of available memory after allocation.")
                if host["availableDisk"] < size["disk"] + 5:
                    raise APIError(409, "Insufficient free storage on the host.")
                vm_id = str(uuid.uuid4())
                try:
                    db.execute("INSERT INTO instances (id,name,preset,cpu,ram,disk,created,os,network,blueprint,scenario) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                               (vm_id, name, preset, size["cpu"], size["ram"], size["disk"], now(), os_name, network, blueprint, scenario))
                    if options:
                        self.launch_options[vm_id] = options
                except sqlite3.IntegrityError:
                    raise APIError(409, "An instance with this name already exists.") from None
                console_password = secrets.token_hex(12)
                if image["family"] == "windows":
                    # Windows enforces password complexity: add upper case and a symbol.
                    console_password = secrets.token_hex(10) + "-Aa1"
                    self.windows_passwords[vm_id] = console_password
                result = subprocess.run(
                    ["openssl", "passwd", "-6", "-stdin"], input=console_password + "\n",
                    text=True, capture_output=True, check=True, timeout=5,
                )
                db.execute("INSERT INTO console_credentials VALUES (?,?)", (vm_id, result.stdout.strip()))
            else:
                if action in ("snapshot", "restore", "snapshot-delete", "backup", "backup-restore", "backup-delete") and (
                        not isinstance(arg, str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,28}[a-z0-9]", arg)):
                    raise APIError(400, "Use 3–30 lowercase letters, numbers or hyphens for the name.")
                row = db.execute("SELECT name FROM instances WHERE id=?", (vm_id,)).fetchone()
                if row is None:
                    raise APIError(404, "Instance not found.")
                name = row["name"]
                busy = db.execute(
                    "SELECT 1 FROM jobs WHERE vm_id=? AND status IN (?,?)", (vm_id, *ACTIVE)
                ).fetchone()
                if busy:
                    raise APIError(409, "An operation is already in progress for this instance.")
            job = str(uuid.uuid4())
            db.execute("INSERT INTO jobs (id,vm_id,name,action,status,message,created,updated,arg) VALUES (?,?,?,?,?,?,?,?,?)",
                       (job, vm_id, name, action, "queued", "Waiting for worker", now(), now(), arg))
        result = {"job": job, "instance": vm_id}
        if action == "create":
            result["user"] = image["user"]
        if console_password is not None:
            result["consolePassword"] = console_password
        return result

    def audit(self, event, detail=""):
        """Record a security event. The table keeps the latest 500 rows."""
        with self.db() as db:
            db.execute("INSERT INTO audit (ts, event, detail) VALUES (?,?,?)", (now(), event, str(detail)[:200]))
            db.execute("DELETE FROM audit WHERE id <= (SELECT max(id) FROM audit) - 500")

    def set_job(self, job, status, message):
        with self.db() as db:
            db.execute("UPDATE jobs SET status=?,message=?,updated=? WHERE id=?",
                       (status, message, now(), job["id"]))

    def work(self, stop, configure=False):
        while not stop.is_set():
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                condition = "action = 'configure'" if configure else "action != 'configure'"
                job = db.execute(f"SELECT * FROM jobs WHERE status='queued' AND {condition} ORDER BY rowid LIMIT 1").fetchone()
                if job:
                    db.execute("UPDATE jobs SET status='running',updated=? WHERE id=?", (now(), job["id"]))
                    vm = db.execute("SELECT * FROM instances WHERE id=?", (job["vm_id"],)).fetchone()
                    if vm is not None:
                        vm = dict(vm)
                        credential = db.execute("SELECT password_hash FROM console_credentials WHERE vm_id=?",
                                                (vm["id"],)).fetchone()
                        if credential is not None:
                            vm["console_password_hash"] = credential[0]
            if not job:
                stop.wait(0.5)
                continue
            log = lambda message: self.set_job(job, "running", message)
            try:
                if vm is None:
                    raise RuntimeError("The instance no longer exists.")
                action = job["action"]
                custom = None
                if action == "configure":
                    custom = self.run_blueprint(vm, log, stop)
                elif action == "create":
                    if self.compute.host()["availableRam"] < vm["ram"] + 2:
                        raise RuntimeError("Host memory fell below the required reserve.")
                    vm["options"] = self.launch_options.pop(vm["id"], {})
                    if OS_CATALOG[vm["os"]]["family"] == "windows":
                        vm["windows_password"] = self.windows_passwords.pop(vm["id"], None)
                        if not vm["windows_password"]:
                            raise RuntimeError("The Windows password was lost during a restart. Delete and recreate the instance.")
                    self.compute.create(vm, log)
                    if OS_CATALOG[vm["os"]]["family"] == "windows":
                        with self.db() as db:
                            db.execute("DELETE FROM console_credentials WHERE vm_id=?", (vm["id"],))
                            db.execute("UPDATE jobs SET status='succeeded',message=?,updated=? WHERE id=?",
                                       ("Windows setup is running unattended and takes about 20 minutes. "
                                        "The instance gets an address when it finishes.", now(), job["id"]))
                        continue
                    log("Waiting for a private IPv4 address")
                    deadline = time.monotonic() + 90
                    while time.monotonic() < deadline and not stop.is_set():
                        state, ip = self.compute.inspect(vm, self.compute.domains())
                        if state == "running" and ip:
                            break
                        stop.wait(2)
                    else:
                        raise RuntimeError("The guest did not obtain a DHCP address in time.")
                else:
                    log("Sending request to the hypervisor")
                    if action == "start" and self.compute.host()["availableRam"] < vm["ram"] + 2:
                        raise RuntimeError("Host memory fell below the required reserve.")
                    self.compute.action(vm, action, log, job["arg"])
                    if action == "stop":
                        deadline = time.monotonic() + 30
                        while time.monotonic() < deadline and not stop.is_set():
                            if self.compute.inspect(vm, self.compute.domains())[0] == "stopped":
                                break
                            stop.wait(1)
                        else:
                            raise RuntimeError("Guest did not shut down in 30 seconds. Check its state before retrying.")
                with self.db() as db:
                    if action == "delete":
                        db.execute("DELETE FROM instances WHERE id=?", (vm["id"],))
                    if action in ("create", "delete"):
                        db.execute("DELETE FROM console_credentials WHERE vm_id=?", (vm["id"],))
                    if action == "create" and vm.get("blueprint"):
                        db.execute("INSERT INTO jobs (id,vm_id,name,action,status,message,created,updated,arg) VALUES (?,?,?,?,?,?,?,?,?)",
                                   (str(uuid.uuid4()), vm["id"], vm["name"], "configure", "queued",
                                    "Waiting to install the application", now(), now(), None))
                    message = custom or (("Guest running on private NAT" if vm.get("network", "nat") == "nat" else f"Guest running on lab network {vm['network']}") if action == "create" else "Operation completed")
                    db.execute("UPDATE jobs SET status='succeeded',message=?,updated=? WHERE id=?",
                               (message, now(), job["id"]))
            except Exception as error:
                self.set_job(job, "failed", str(error)[:1800])

    def run_blueprint(self, vm, log, stop):
        """Wait for SSH, then run the application playbook. Returns the success message."""
        spec = BLUEPRINTS[vm["blueprint"]]
        log("Waiting for the guest to accept SSH")
        deadline = time.monotonic() + 240
        ip = None
        while time.monotonic() < deadline and not stop.is_set():
            state, ip = self.compute.inspect(vm, self.compute.domains())
            if state == "running" and ip and self.compute.ssh_ready(ip):
                break
            stop.wait(3)
        else:
            raise RuntimeError("The guest did not accept SSH in time. Delete it and try again.")
        log(f"Installing {spec['name']} with Ansible")
        self.compute.ansible(ip, spec["playbook"])
        where = f"http://{ip}:{spec['port']}/" if spec["port"] else f"ssh -J shark ubuntu@{ip}"
        return f"{spec['name']} is ready: {where} {spec['hint'].format(ip=ip)}"

    def lab_create(self, name, internet=False):
        if not isinstance(name, str) or not VALID_LAB.fullmatch(name) or name == "nat":
            raise APIError(400, "Use 3–20 lowercase letters, numbers or hyphens. Start with a letter.")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT name, octet FROM networks").fetchall()
            if any(row["name"] == name for row in rows):
                raise APIError(409, "A lab network with this name already exists.")
            if len(rows) >= MAX_LABS:
                raise APIError(409, f"At most {MAX_LABS} lab networks. Delete one first.")
            used = {row["octet"] for row in rows}
            octet = next(number for number in range(11, 100) if number not in used)
            try:
                self.compute.lab_create(name, octet, internet)
            except RuntimeError as error:
                raise APIError(500, str(error)[:300]) from None
            db.execute("INSERT INTO networks (name, octet, created, internet) VALUES (?,?,?,?)", (name, octet, now(), int(internet)))
        return {"name": name, "subnet": f"10.77.{octet}.0/24"}

    def lab_isolate(self, name):
        with self.db() as db:
            row = db.execute("SELECT octet FROM networks WHERE name=?", (name,)).fetchone()
            if row is None:
                raise APIError(404, "Lab network not found.")
            self.compute.lab_isolate(name, row["octet"])
            db.execute("UPDATE networks SET internet=0 WHERE name=?", (name,))

    def scenario_deploy(self, kind, name):
        if kind not in SCENARIO_CATALOG:
            raise APIError(400, "Choose a scenario from the catalog.")
        if not isinstance(name, str) or not VALID_SCENARIO.fullmatch(name):
            raise APIError(400, "Use 3–12 lowercase letters, numbers or hyphens. Start with a letter.")
        need = {"cpu": 0, "ram": 0}
        for member in SCENARIO_CATALOG[kind]["members"]:
            floors = [OS_CATALOG[member["os"]]["minimum"], PRESETS["standard"]]
            if member.get("blueprint"):
                floors.append(BLUEPRINTS[member["blueprint"]]["minimum"])
            for key in need:
                need[key] += max(floor[key] for floor in floors)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            used = db.execute("SELECT count(*), coalesce(sum(ram),0), coalesce(sum(cpu),0) FROM instances").fetchone()
            count = len(SCENARIO_CATALOG[kind]["members"])
            if (used[0] + count > MAX_INSTANCES or used[1] + need["ram"] > MAX_RAM or used[2] + need["cpu"] > MAX_CPU):
                raise APIError(409, f"Project quota exceeded: this scenario needs {count} instances, {need['cpu']} vCPU and {need['ram']} GiB RAM.")
            if self.compute.host()["availableRam"] < need["ram"] + 2:
                raise APIError(409, f"The host needs {need['ram'] + 2} GiB of available memory. Stop or delete instances first.")
            if db.execute("SELECT 1 FROM scenarios WHERE name=?", (name,)).fetchone() or db.execute(
                    "SELECT 1 FROM instances WHERE name LIKE ?", (name + "-%",)).fetchone() or db.execute(
                    "SELECT 1 FROM networks WHERE name=?", (name,)).fetchone():
                raise APIError(409, "This name is already in use.")
            ident = str(uuid.uuid4())
            db.execute("INSERT INTO scenarios VALUES (?,?,?,?,?,?)",
                       (ident, name, kind, "queued", "Waiting for the scenario worker", now()))
        return {"id": ident}

    def scenario_delete(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM scenarios WHERE id=?", (ident,)).fetchone()
            if row is None:
                raise APIError(404, "Scenario not found.")
            if row["status"] in ("queued", "running", "deleting", "delete-queued"):
                raise APIError(409, "Wait for the scenario to finish before deleting it.")
            db.execute("UPDATE scenarios SET status='delete-queued', message='Deleting the instances' WHERE id=?", (ident,))
        return {}

    def scenario_credentials(self, ident):
        """Console passwords created with the scenario's instances. Returned once, then forgotten."""
        entries = self.scenarios.secrets.pop(ident, None)
        if not entries:
            raise APIError(404, "No credentials are held for this scenario. They are shown once.")
        return {"credentials": [{"instance": name, "user": item["user"], "password": item["password"]}
                                for name, item in entries.items() if item["password"]]}

    def audit_list(self, limit=30):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT ts, event, detail FROM audit ORDER BY id DESC LIMIT ?", (limit,))]

    def scenario_list(self):
        with self.db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM scenarios ORDER BY created DESC")]
            members = db.execute("SELECT scenario, name FROM instances WHERE scenario IS NOT NULL ORDER BY created").fetchall()
        for row in rows:
            row["members"] = [item["name"] for item in members if item["scenario"] == row["id"]]
            row["credentials"] = row["id"] in self.scenarios.secrets
        return rows

    def lab_delete(self, name):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM networks WHERE name=?", (name,)).fetchone() is None:
                raise APIError(404, "Lab network not found.")
            if db.execute("SELECT 1 FROM instances WHERE network=?", (name,)).fetchone():
                raise APIError(409, "Delete or move the instances on this network first.")
            try:
                self.compute.lab_delete(name)
            except RuntimeError as error:
                raise APIError(500, str(error)[:300]) from None
            db.execute("DELETE FROM networks WHERE name=?", (name,))
        return {}

    def labs(self):
        with self.db() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM networks ORDER BY octet")]
            counts = dict(db.execute("SELECT network, count(*) FROM instances GROUP BY network").fetchall())
        try:
            active = self.compute.active_networks()
        except RuntimeError:
            active = set()
        return [{"name": row["name"], "subnet": f"10.77.{row['octet']}.0/24", "gateway": f"10.77.{row['octet']}.1", "internet": bool(row["internet"]),
                 "instances": counts.get(row["name"], 0), "active": self.compute.LAB_PREFIX + row["name"] in active,
                 "created": row["created"]} for row in rows]

    def sample(self, stop):
        """Record CPU and memory of running guests every five seconds, one minute of history."""
        last = {}
        while not stop.is_set():
            try:
                stats = self.compute.stats()
                taken = time.monotonic()
                with self.db() as db:
                    guests = {"sc-" + row["name"]: (row["name"], row["cpu"])
                              for row in db.execute("SELECT name, cpu FROM instances")}
                for domain, row in stats.items():
                    if domain not in guests:
                        continue
                    name, cpus = guests[domain]
                    cpu_time = int(row.get("cpu.time", 0))
                    previous = last.get(domain)
                    last[domain] = (taken, cpu_time)
                    if previous and taken > previous[0]:
                        percent = (cpu_time - previous[1]) / ((taken - previous[0]) * 1e9 * cpus) * 100
                        memory = int(row.get("balloon.rss", row.get("balloon.current", 0))) / 1048576
                        self.metrics.setdefault(name, deque(maxlen=60)).append(
                            {"cpu": round(max(0.0, min(100.0, percent)), 1), "ram": round(memory, 2)})
            except Exception:
                pass
            stop.wait(5)

    def overview(self):
        with self.db() as db:
            instances = [dict(row) for row in db.execute("SELECT * FROM instances ORDER BY created DESC")]
            jobs = [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 100")]
        domains = self.compute.domains()
        latest = {}
        for job in jobs:
            latest.setdefault(job["vm_id"], job)
        for vm in instances:
            state, vm["ip"] = self.compute.inspect(vm, domains)
            job = latest.get(vm["id"])
            vm["state"] = "error" if state == "absent" else state
            if job and job["status"] in ACTIVE:
                vm["state"] = {"create": "provisioning", "delete": "deleting", "stop": "stopping",
                               "reboot": "rebooting", "start": "starting",
                               "configure": "configuring"}.get(job["action"], "working")
            vm["lastOperation"] = job
            vm["metrics"] = list(self.metrics.get(vm["name"], ())) if state == "running" else []
            try:
                vm["snapshots"] = self.compute.snapshots(vm, domains)
            except RuntimeError:
                vm["snapshots"] = []
            vm["backups"] = self.compute.backups(vm)
        return {
            "instances": instances, "jobs": jobs, "catalog": PRESETS, "images": OS_CATALOG, "labs": self.labs(),
            "scenarios": self.scenario_list(),
            "audit": self.audit_list(),
            "scenarioCatalog": {key: {"name": item["name"], "description": item["description"],
                                      "members": [{"suffix": m["suffix"], "os": OS_CATALOG[m["os"]]["name"]} for m in item["members"]]}
                                for key, item in SCENARIO_CATALOG.items()},
            "blueprints": {key: {k: v for k, v in spec.items() if k != "playbook"} for key, spec in BLUEPRINTS.items()}, "host": self.compute.host(),
            "quota": {"instances": MAX_INSTANCES, "ram": MAX_RAM, "cpu": MAX_CPU},
            "region": "shark-01", "network": self.compute.network,
        }


class Handler(BaseHTTPRequestHandler):
    server_version = "SharkCloud"
    sys_version = ""

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def response(self, status, payload, mime="application/json", cookie=None):
        if mime == "application/json":
            payload = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(payload)

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise APIError(415, "Expected JSON.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError()
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (UnicodeDecodeError, ValueError):
            raise APIError(400, "Invalid request body.") from None

    def session(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        token = cookie.get("shark_cloud")
        if not token:
            return None
        with self.server.auth_lock:
            expiry = self.server.sessions.get(token.value, 0)
            if expiry > time.monotonic():
                return token.value
        return None

    def check_origin(self):
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            raise APIError(403, "Cross-origin request denied.")

    def client_ip(self):
        peer = self.client_address[0]
        if peer == "127.0.0.1":
            forwarded = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            if forwarded and len(forwarded) <= 64:
                return forwarded
        return peer

    def login(self):
        value = self.body().get("password")
        if not isinstance(value, str):
            raise APIError(400, "Enter your access key.")
        with self.server.auth_lock:
            clock = time.monotonic()
            failures = self.server.failures
            failures[:] = [t for t in failures if t > clock - 60]
            if len(failures) >= 12:
                self.server.cloud.audit("login_blocked", "Too many failed attempts in one minute")
                raise APIError(429, "Too many attempts. Retry in one minute.")
            digest = hashlib.sha256(value.encode()).hexdigest()
            if not hmac.compare_digest(digest, self.server.key_hash):
                failures.append(clock)
                self.server.cloud.audit("login_failed", f"Wrong access key from {self.client_ip()}")
                raise APIError(401, "Invalid access key.")
            sessions = self.server.sessions
            for token in list(sessions):
                if sessions[token] <= clock:
                    del sessions[token]
            if len(sessions) >= 64:
                del sessions[next(iter(sessions))]
            token = secrets.token_urlsafe(32)
            sessions[token] = clock + 28800
        self.server.cloud.audit("login", f"Operator signed in from {self.client_ip()}")
        self.response(200, {"authenticated": True},
                      cookie=f"shark_cloud={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800")

    def dispatch(self, method):
        path = urlsplit(self.path).path
        if self.headers.get("Host") not in self.server.allowed_hosts:
            raise APIError(403, "Host is not permitted.")
        if method == "POST":
            self.check_origin()
        if path == "/api/session" and method == "GET":
            return self.response(200, {"authenticated": bool(self.session())})
        if path == "/api/session" and method == "POST":
            return self.login()
        if path.startswith("/api/"):
            session = self.session()
            if not session:
                raise APIError(401, "Sign in to continue.")
            if path == "/api/logout" and method == "POST":
                with self.server.auth_lock:
                    self.server.sessions.pop(session, None)
                self.server.cloud.audit("logout", "Operator signed out")
                return self.response(200, {}, cookie="shark_cloud=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
            if path == "/api/overview" and method == "GET":
                return self.response(200, self.server.cloud.overview())
            if path == "/api/instances" and method == "POST":
                body = self.body()
                return self.response(202, self.server.cloud.submit("create", name=body.get("name"),
                                                                    preset=body.get("preset"),
                                                                    os_name=body.get("os", "ubuntu"),
                                                                    network=body.get("network", "nat"),
                                                                    blueprint=body.get("blueprint") or None))
            if path == "/api/networks" and method == "POST":
                return self.response(201, self.server.cloud.lab_create(self.body().get("name")))
            if path == "/api/scenarios" and method == "POST":
                body = self.body()
                return self.response(202, self.server.cloud.scenario_deploy(body.get("kind"), body.get("name")))
            scenario = re.fullmatch(r"/api/scenarios/([0-9a-f-]{36})/(delete|credentials)", path)
            if scenario and method == "POST":
                cloud = self.server.cloud
                return self.response(200, cloud.scenario_delete(scenario[1]) if scenario[2] == "delete"
                                     else cloud.scenario_credentials(scenario[1]))
            lab = re.fullmatch(r"/api/networks/([a-z][a-z0-9-]{1,18}[a-z0-9])/delete", path)
            if lab and method == "POST":
                return self.response(200, self.server.cloud.lab_delete(lab[1]))
            action = re.fullmatch(
                r"/api/instances/([0-9a-f-]{36})/(start|stop|reboot|delete|snapshot|restore|snapshot-delete|backup|backup-restore|backup-delete)", path)
            if action and method == "POST":
                body = self.body() if action[2] not in ("start", "stop", "reboot", "delete") else {}
                arg = body.get("name") or body.get("snapshot")
                return self.response(202, self.server.cloud.submit(action[2], vm_id=action[1], arg=arg))
        elif method == "GET":
            files = {"/": "index.html", "/styles.css": "styles.css", "/app.js": "app.js",
                     "/hero.webp": "hero.webp", "/display.woff2": "display.woff2",
                     "/body.woff2": "body.woff2", "/favicon.svg": "favicon.svg"}
            if path == "/demo":
                self.send_response(308)
                self.send_header("Location", "/demo/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if path.startswith("/demo/"):
                directory = BASE / "demo"
                path = path.removeprefix("/demo")
                files["/demo.js"] = "demo.js"
            else:
                directory = BASE / "static"
            if path in files:
                file = directory / files[path]
                if file.is_file():
                    mime = mimetypes.guess_type(file)[0] or "application/octet-stream"
                    return self.response(200, file.read_bytes(), mime)
        raise APIError(404, "Page not found.")

    def handle_request(self, method):
        try:
            self.dispatch(method)
        except APIError as error:
            self.response(error.status, {"error": error.message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as error:
            self.log_error("%s", error)
            self.response(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "The control plane is temporarily unavailable."})

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")


def main():
    os.umask(0o077)
    key_hash = os.environ["SHARK_CLOUD_KEY_SHA256"]
    if not re.fullmatch(r"[0-9a-f]{64}", key_hash):
        raise ValueError("Invalid operator key hash.")
    compute = Compute(os.environ["SHARK_CLOUD_STORAGE"], os.environ["SHARK_CLOUD_IMAGE"],
                      os.environ["SHARK_CLOUD_PUBLIC_KEY"])
    cloud = Cloud(os.environ["SHARK_CLOUD_DB"], compute)
    server = ThreadingHTTPServer((os.environ.get("SHARK_CLOUD_BIND", "127.0.0.1"),
                                  int(os.environ.get("SHARK_CLOUD_PORT", "7440"))), Handler)
    server.cloud, server.key_hash = cloud, key_hash
    bind, port = server.server_address
    server.allowed_hosts = {f"{bind}:{port}", f"127.0.0.1:{port}", f"localhost:{port}"}
    server.allowed_hosts.update(filter(None, os.environ.get("SHARK_CLOUD_HOSTS", "").split(",")))
    server.sessions, server.failures, server.auth_lock = {}, [], threading.Lock()
    stop = threading.Event()
    sampler = threading.Thread(target=cloud.sample, args=(stop,), daemon=True)
    sampler.start()
    configurer = threading.Thread(target=cloud.work, args=(stop, True), daemon=True)
    configurer.start()
    scenario_worker = threading.Thread(target=cloud.scenarios.work, args=(stop,), daemon=True)
    scenario_worker.start()
    worker = threading.Thread(target=cloud.work, args=(stop,), daemon=True)
    worker.start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        worker.join(timeout=5)
        server.server_close()


if __name__ == "__main__":
    main()
