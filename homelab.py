"""Home-lab monitoring inside the Shark workspace.

Host metrics, service checks, Docker containers, disks, backup status, VPN peers, push alerts and a
dead man's switch. The gateway serves these natively, so there is one console, one login and one service.
"""

import asyncio
from collections import deque
from datetime import datetime
import json
import os
from pathlib import Path
import re
import time

from aiohttp import ClientError, ClientSession, ClientTimeout, TCPConnector
import psutil

NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
PROTECTED = re.compile(r"^(shark|.*dockerproxy)")


def read_secret(path):
    """A secret kept in a file readable only by the service. Missing or empty means not configured."""
    try:
        return Path(path).read_text().strip() if path else ""
    except OSError:
        return ""


def load_config(path):
    return load_config_from_dict(json.loads(Path(path).read_text()))


def load_config_from_dict(config):
    config.setdefault("name", "Shark")
    config.setdefault("host_ip", "127.0.0.1")
    config.setdefault("services", [])
    config.setdefault("disks", [])
    config.setdefault("docker_url", "http://127.0.0.1:2375")
    config.setdefault("backups_dir", "")
    config.setdefault("ntfy_url", "https://ntfy.sh")
    config.setdefault("netbird_url", "https://api.netbird.io")
    return config


def demux_docker_log(raw):
    """Docker multiplexes stdout and stderr: 8 header bytes, then the payload."""
    out, i = [], 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2) and raw[i + 1:i + 4] == b"\x00\x00\x00":
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        out.append(raw[i + 8:i + 8 + size].decode("utf-8", "replace"))
        i += 8 + size
    return "".join(out) if out else raw.decode("utf-8", "replace")


def build_checks(host, disks, services, containers, backups):
    """Human-readable problems, worst first. One 'ok' entry when nothing is wrong."""
    checks = []

    def add(level, text):
        checks.append({"level": level, "text": text})

    for disk in disks:
        if disk.get("mounted") and disk["percent"] >= 90:
            add("crit", f"Disk “{disk['name']}” is {disk['percent']:.0f}% full")
        elif disk.get("mounted") and disk["percent"] >= 80:
            add("warn", f"Disk “{disk['name']}” is {disk['percent']:.0f}% full")
    if host["mem"] >= 92:
        add("crit", f"Memory is saturated ({host['mem']:.0f}%)")
    elif host["mem"] >= 85:
        add("warn", f"Memory is high ({host['mem']:.0f}%)")
    if host["temp"] and host["temp"] >= 85:
        add("crit", f"Temperature is high ({host['temp']} °C)")
    elif host["temp"] and host["temp"] >= 75:
        add("warn", f"Temperature to watch ({host['temp']} °C)")
    for service in services:
        if not service["up"]:
            add("crit", f"Service “{service['name']}” does not answer")
    for container in containers:
        if container["state"] != "running":
            add("crit", f"Container “{container['name']}” is stopped ({container['status']})")
    if backups and backups.get("available") and backups.get("last") and not backups.get("in_progress") \
            and backups["last"]["age_h"] > 72:
        add("warn", f"No backup of the laptop for {int(backups['last']['age_h'] // 24)} days")
    if not checks:
        add("ok", "Everything is in order")
    return checks


def alert_key(text):
    return re.sub(r"\d+", "#", text)


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def backups_info(directory, now=None):
    now = now or time.time()
    folder = Path(directory) if directory else None
    info = {"available": bool(folder and folder.is_dir()), "snapshots": [], "in_progress": None, "last": None}
    if not info["available"]:
        return info
    days = sorted(d for d in folder.iterdir() if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name))
    info["snapshots"] = [d.name for d in days][-14:]
    if days:
        # rsync-style backups keep the source's modification time, so trust the date in the folder name.
        taken = datetime.strptime(days[-1].name, "%Y-%m-%d").timestamp()
        info["last"] = {"name": days[-1].name, "age_h": round(max(now - taken, 0) / 3600, 1)}
    running = folder / "in-progress"
    if running.is_dir():
        info["in_progress"] = {"size": dir_size(running), "age_h": round((now - running.stat().st_mtime) / 3600, 1)}
    return info


def mounted_paths(table="/proc/self/mounts"):
    """Mount points backed by a real filesystem. An autofs placeholder alone does not count."""
    paths = set()
    try:
        with open(table, encoding="utf-8") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) > 2 and fields[2] != "autofs":
                    paths.add(fields[1].replace("\\040", " "))
    except OSError:
        pass
    return paths


class HomeLab:
    def __init__(self, config, ntfy_topic="", netbird_token="", healthcheck_url=""):
        self.config = config
        self.ntfy_topic = ntfy_topic
        self.netbird_token = netbird_token
        self.healthcheck_url = healthcheck_url
        self.history = deque(maxlen=240)  # 240 samples of 15 s is one hour
        self.net = {"t": time.time(), "rx": 0, "tx": 0}
        self.backup_cache = {"t": 0, "data": None}
        self.session = None
        self.tasks = []

    # ------------------------------------------------------------------- metrics
    @staticmethod
    def temperature():
        try:
            best = None
            for entries in psutil.sensors_temperatures().values():
                for entry in entries:
                    if entry.current and (best is None or entry.current > best):
                        best = entry.current
            return round(best, 1) if best is not None else None
        except Exception:
            return None

    def net_rate(self):
        counters = psutil.net_io_counters()
        now = time.time()
        elapsed = max(now - self.net["t"], 0.001)
        rx = (counters.bytes_recv - self.net["rx"]) / elapsed if self.net["rx"] else 0.0
        tx = (counters.bytes_sent - self.net["tx"]) / elapsed if self.net["tx"] else 0.0
        self.net.update(t=now, rx=counters.bytes_recv, tx=counters.bytes_sent)
        return max(rx, 0.0), max(tx, 0.0)

    def snapshot(self):
        memory = psutil.virtual_memory()
        rx, tx = self.net_rate()
        return {"t": int(time.time()), "cpu": psutil.cpu_percent(interval=None), "mem": memory.percent,
                "mem_used": memory.used, "mem_total": memory.total, "temp": self.temperature(),
                "rx": rx, "tx": tx, "load": [round(value, 2) for value in os.getloadavg()],
                "uptime": int(time.time() - psutil.boot_time()), "cores": psutil.cpu_count()}

    def disks(self):
        rows = []
        mounted = mounted_paths()
        for disk in self.config["disks"]:
            path = disk["path"]
            try:
                # Decide from the mount table alone: touching an idle or dead automount point
                # triggers the mount and can block forever when the disk is unplugged.
                if path != "/" and os.path.normpath(path) not in mounted:
                    rows.append({"name": disk["name"], "mounted": False})
                    continue
                usage = psutil.disk_usage(path)
                rows.append({"name": disk["name"], "mounted": True, "total": usage.total,
                             "used": usage.used, "percent": usage.percent})
            except OSError:
                rows.append({"name": disk["name"], "mounted": False})
        return rows

    # ------------------------------------------------------ services, containers
    async def check_service(self, service):
        started = time.time()
        up, code = False, None
        try:
            async with self.session.get(service["check"], ssl=False, timeout=ClientTimeout(total=4)) as reply:
                code = reply.status
                up = reply.status < 500
        except (ClientError, TimeoutError, OSError):
            pass
        return {"name": service["name"], "group": service["group"], "link": service["link"],
                "icon": service.get("icon", ""), "up": up, "code": code, "ms": int((time.time() - started) * 1000)}

    async def containers(self):
        try:
            async with self.session.get(f"{self.config['docker_url']}/containers/json", params={"all": "1"},
                                        timeout=ClientTimeout(total=4)) as reply:
                reply.raise_for_status()
                return [{"name": item["Names"][0].lstrip("/"), "state": item["State"], "status": item["Status"],
                         "image": item["Image"].split("@")[0][-40:]} for item in await reply.json()]
        except (ClientError, TimeoutError, OSError, ValueError, KeyError):
            return []

    async def restart_container(self, name):
        if not NAME.fullmatch(name):
            raise ValueError("Invalid container name.")
        if PROTECTED.match(name):
            raise PermissionError("This container belongs to Shark and cannot be restarted from here.")
        async with self.session.post(f"{self.config['docker_url']}/containers/{name}/restart",
                                     timeout=ClientTimeout(total=30)) as reply:
            if reply.status >= 300:
                raise RuntimeError(f"Docker answered {reply.status}.")

    async def container_logs(self, name, tail=200):
        if not NAME.fullmatch(name):
            raise ValueError("Invalid container name.")
        tail = max(10, min(tail, 1000))
        async with self.session.get(f"{self.config['docker_url']}/containers/{name}/logs",
                                    params={"stdout": "1", "stderr": "1", "tail": str(tail), "timestamps": "1"},
                                    timeout=ClientTimeout(total=15)) as reply:
            if reply.status >= 300:
                raise RuntimeError(f"Docker answered {reply.status}.")
            raw = await reply.read()
        return {"name": name, "log": demux_docker_log(raw)[-60000:]}

    # ------------------------------------------------------------------- reports
    def backups(self):
        now = time.time()
        if self.backup_cache["data"] and now - self.backup_cache["t"] < 300:
            return self.backup_cache["data"]
        data = backups_info(self.config["backups_dir"], now)
        self.backup_cache.update(t=now, data=data)
        return data

    async def collect(self, host=None):
        host = host or self.snapshot()
        disks = await asyncio.to_thread(self.disks)
        backups = await asyncio.to_thread(self.backups)
        services, containers = await asyncio.gather(
            asyncio.gather(*[self.check_service(item) for item in self.config["services"]]), self.containers())
        services = list(services)
        return {"host": host, "disks": disks, "services": services, "containers": containers,
                "checks": build_checks(host, disks, services, containers, backups), "host_ip": self.config["host_ip"]}

    async def vpn(self):
        if not self.netbird_token:
            return {"configured": False, "peers": []}
        try:
            async with self.session.get(self.config["netbird_url"] + "/api/peers", timeout=ClientTimeout(total=8),
                                        headers={"Authorization": f"Token {self.netbird_token}",
                                                 "Accept": "application/json"}) as reply:
                reply.raise_for_status()
                peers = await reply.json()
            return {"configured": True, "peers": [
                {"name": p.get("name"), "ip": p.get("ip"), "connected": p.get("connected"),
                 "last_seen": p.get("last_seen"), "os": p.get("os"), "version": p.get("version")} for p in peers]}
        except (ClientError, TimeoutError, OSError, ValueError) as error:
            return {"configured": True, "error": str(error)[:200], "peers": []}

    def public_config(self):
        return {"name": self.config["name"], "host_ip": self.config["host_ip"], "services": self.config["services"]}

    # -------------------------------------------------------------------- alerts
    def notify_status(self):
        return {"configured": bool(self.ntfy_topic), "server": self.config["ntfy_url"],
                "topic": self.ntfy_topic[:3] + "…" if self.ntfy_topic else ""}

    async def notify(self, title, message, priority=3, tags=None):
        if not self.ntfy_topic:
            return False
        for _ in range(3):
            try:
                async with self.session.post(
                        self.config["ntfy_url"], timeout=ClientTimeout(total=25),
                        json={"topic": self.ntfy_topic, "title": title, "message": message,
                              "priority": priority, "tags": tags or []}) as reply:
                    if reply.status < 300:
                        return True
            except (ClientError, TimeoutError, OSError):
                pass
            await asyncio.sleep(2)
        return False

    async def sampler(self):
        psutil.cpu_percent(interval=None)
        while True:
            await asyncio.sleep(15)
            sample = self.snapshot()
            self.history.append({key: sample[key] for key in ("t", "cpu", "mem", "temp", "rx", "tx")})

    async def alerter(self):
        """Notify when a problem lasts two checks in a row, then again when it is resolved."""
        seen, sent = {}, {}
        await asyncio.sleep(60)
        while True:
            try:
                data = await self.collect({"mem": psutil.virtual_memory().percent, "temp": self.temperature()})
                current = {alert_key(c["text"]): c for c in data["checks"] if c["level"] != "ok"}
                for key, check in current.items():
                    seen[key] = seen.get(key, 0) + 1
                    if seen[key] >= 2 and key not in sent:
                        critical = check["level"] == "crit"
                        if await self.notify("Shark: " + ("problem" if critical else "to watch"), check["text"],
                                             4 if critical else 3, ["rotating_light" if critical else "warning"]):
                            sent[key] = check["text"]
                for key in list(seen):
                    if key not in current:
                        seen.pop(key)
                        if key in sent:
                            await self.notify("Shark: resolved", sent.pop(key), 3, ["white_check_mark"])
            except Exception:
                pass
            await asyncio.sleep(30)

    async def heartbeat(self):
        """Ping an external dead man's switch every minute. If the host or Shark dies the pings stop."""
        if not self.healthcheck_url:
            return
        while True:
            try:
                async with self.session.get(self.healthcheck_url, timeout=ClientTimeout(total=15)):
                    pass
            except (ClientError, TimeoutError, OSError):
                pass
            await asyncio.sleep(60)

    async def start(self):
        self.session = ClientSession(connector=TCPConnector(limit=20))
        self.snapshot()
        self.tasks = [asyncio.create_task(self.sampler()), asyncio.create_task(self.alerter()),
                      asyncio.create_task(self.heartbeat())]

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.session:
            await self.session.close()
