#!/usr/bin/python3
"""Collect a read-only maintenance report for the Shark gateway."""

from datetime import datetime, timedelta, timezone
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import apt

REPORT = Path("/var/lib/shark-maintenance/report.json")
HOMELAB_CONFIG = Path(os.environ.get("SHARK_HOMELAB_CONFIG", "/etc/shark-cloud/homelab.json"))
APT_REFRESH = Path("/var/lib/apt/periodic/update-success-stamp")
ACTION_NAMES = ("Upgrade", "Install", "Remove", "Purge")
APT_PACKAGE = re.compile(r"(?:^|, )([a-z0-9][a-z0-9+.-]*(?::[a-z0-9-]+)?) \(([^)]*)\)")


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def command_json(*args):
    try:
        result = subprocess.run(args, capture_output=True, timeout=6)
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}


def configured_disks():
    try:
        disks = json.loads(HOMELAB_CONFIG.read_text(encoding="utf-8")).get("disks", [])
        parsed = [(item["name"], item["path"]) for item in disks if item.get("name") and item.get("path")]
        if parsed:
            return parsed
    except (OSError, ValueError, TypeError):
        pass
    return [("System", "/"), ("Games SSD", "/mnt/jeux"), ("Data SSD", "/mnt/donnees")]


def storage():
    volumes = []
    for label, target in configured_disks():
        mounts = command_json("findmnt", "--json", "--mountpoint", target, "-o", "FSTYPE").get("filesystems", [])
        filesystem = next((entry["fstype"] for entry in mounts if entry["fstype"] != "autofs"), None)
        if not filesystem:
            continue
        try:
            space = os.statvfs(target)
        except OSError:
            continue
        used = (space.f_blocks - space.f_bfree) * space.f_frsize
        free = space.f_bavail * space.f_frsize
        total = space.f_blocks * space.f_frsize
        percent = round(100 * used / (used + free), 1) if used + free else 0
        volumes.append({"name": label, "mount": target, "type": filesystem, "total": total,
                        "used": used, "available": free, "percent": percent})
    return volumes


def disk_health():
    devices = command_json("lsblk", "--json", "--nodeps", "-o", "NAME,TYPE").get("blockdevices", [])
    disks = []
    for device in devices:
        name = device["name"]
        if device["type"] != "disk" or not re.fullmatch(r"nvme\d+n\d+", name):
            continue
        result = command_json("/usr/sbin/smartctl", "-H", "-A", "-j", f"/dev/{name}")
        health = result.get("nvme_smart_health_information_log", {})
        disks.append({
            "device": name,
            "model": result.get("model_name"),
            "passed": result.get("smart_status", {}).get("passed"),
            **{key: health.get(key) for key in ("temperature", "percentage_used", "available_spare",
                                                "critical_warning", "media_errors", "power_on_hours")},
        })
    return disks


def updates():
    stamp = iso(datetime.fromtimestamp(APT_REFRESH.stat().st_mtime, timezone.utc)) if APT_REFRESH.exists() else None
    packages = []
    try:
        for package in apt.Cache():
            if not package.is_upgradable:
                continue
            candidate = package.candidate
            packages.append({
                "name": package.name, "installed": package.installed.version, "candidate": candidate.version,
                "security": any(origin.archive.endswith("-security") for origin in candidate.origins),
            })
    except (OSError, SystemError, apt.cache.LockFailedException):
        return {"catalog_at": stamp, "packages": None}
    return {"catalog_at": stamp, "packages": sorted(packages, key=lambda item: (not item["security"], item["name"]))}


def parse_history(content):
    for transaction in content.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in transaction.splitlines() if ": " in line)
        if not fields.get("End-Date"):
            continue
        try:
            at = iso(datetime.fromisoformat(" ".join(fields["End-Date"].split())))
        except ValueError:
            continue
        counts, packages = {}, []
        for action in ACTION_NAMES:
            changes = APT_PACKAGE.findall(fields.get(action, ""))
            if changes:
                counts[action.lower()] = len(changes)
                packages.extend({"action": action.lower(), "name": name, "versions": versions}
                                for name, versions in changes[:12])
        if counts:
            yield {"at": at, "counts": counts, "packages": packages, "error": bool(fields.get("Error"))}


def apt_history():
    records = []
    for path in (Path("/var/log/apt/history.log"), Path("/var/log/apt/history.log.1.gz")):
        try:
            if path.suffix == ".gz":
                with gzip.open(path, "rt", errors="replace") as handle:
                    content = handle.read(2_000_000)
            else:
                content = path.read_text(errors="replace")
            records.extend(parse_history(content))
        except (OSError, EOFError):
            continue
    return sorted(records, key=lambda item: item["at"], reverse=True)[:12]


def report():
    now = datetime.now(timezone.utc)
    uptime = float(Path("/proc/uptime").read_text().split()[0])
    package_file = Path("/run/reboot-required.pkgs")
    return {
        "checked_at": iso(now), "boot_at": iso(now - timedelta(seconds=uptime)),
        "kernel": os.uname().release,
        "reboot": {
            "required": Path("/run/reboot-required").exists(),
            "packages": sorted(set(package_file.read_text().splitlines())) if package_file.exists() else [],
        },
        "volumes": storage(), "disks": disk_health(), "updates": updates(), "history": apt_history(),
    }


def main():
    data = report()
    with TemporaryDirectory(dir=REPORT.parent) as staging:
        temporary = Path(staging) / REPORT.name
        temporary.write_text(json.dumps(data, ensure_ascii=False) + "\n")
        temporary.chmod(0o640)
        temporary.replace(REPORT)
    print(f"Maintenance report written: {len(data['volumes'])} volume(s), {len(data['disks'])} SSD(s).")


if __name__ == "__main__":
    main()
