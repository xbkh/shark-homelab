#!/usr/bin/python3
"""Sample the Sharkoon's network locally and notify on confirmed transitions."""

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

HOMELAB_CONFIG = Path(os.environ.get("SHARK_HOMELAB_CONFIG", "/etc/shark-cloud/homelab.json"))
NTFY_TOPIC_FILE = Path(os.environ.get("SHARK_NTFY_TOPIC_FILE", "/etc/shark-cloud/ntfy-topic"))
LEGACY_ENV = Path(os.environ.get("SHARK_LEGACY_ENV_FILE", Path.home() / "cloud/shark/.env"))
STATE = Path("/var/lib/shark-diagnostics/status.json")
THRESHOLD = 2
APPLICATIONS = {"Nextcloud", "Immich", "AdGuard Home"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def command(*args, timeout=5):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def load_homelab_config():
    for candidate in (HOMELAB_CONFIG, LEGACY_ENV.with_name("config.json")):
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def shark_settings():
    config = load_homelab_config()
    url = config.get("ntfy_url") or "https://ntfy.sh"
    topic = ""
    try:
        topic = NTFY_TOPIC_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if not topic:
        try:
            settings = {}
            for line in LEGACY_ENV.read_text(encoding="utf-8").splitlines():
                name, _, value = line.partition("=")
                if name in {"NTFY_TOPIC", "NTFY_URL"}:
                    settings[name] = value.strip().strip("\"'")
            url = settings.get("NTFY_URL") or url
            topic = settings.get("NTFY_TOPIC", "")
        except OSError:
            pass
    return url, topic


def request(url, payload=None):
    headers = {"User-Agent": "Shark-Diagnostics/1"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers), timeout=5) as response:
            return response.status
    except HTTPError as error:
        return error.code
    except (URLError, TimeoutError, OSError):
        return None


def http_probe(url, expect_client_response=False):
    started = monotonic()
    code = request(url)
    elapsed = (monotonic() - started) * 1000
    ok = code is not None and 200 <= code < (500 if expect_client_response else 400)
    return ok, f"HTTP {code} ({elapsed:.0f} ms)" if code is not None else "Pas de réponse HTTP"


def observation(ok, detail, **metrics):
    return {"ok": ok, "detail": detail, **metrics}


def measure(notify_url):
    readings = {}
    route_list = json.loads(command("ip", "-j", "-4", "route", "show", "default") or "[]")
    route = min(route_list, key=lambda item: item.get("metric", 0), default={})
    interface = route.get("dev")
    gateway = route.get("gateway")
    readings["Route locale"] = observation(bool(interface), interface or "Aucune route IPv4 par défaut")
    if interface and gateway:
        ping = command("ping", "-n", "-I", interface, "-c", "1", "-W", "2", gateway)
        latency = re.search(r"time[=<]([0-9.]+) ms", ping or "")
        detail = f"{gateway} en {latency[1]} ms" if latency else f"{gateway} ne répond pas au ping"
        readings["Passerelle locale"] = observation(
            ping is not None, detail, latency_ms=float(latency[1]) if latency else None
        )
        radio = command("iw", "dev", interface, "link") or ""
        signal = re.search(r"signal:\s*(-?\d+) dBm", radio)
        frequency = re.search(r"freq:\s*(\d+(?:\.\d+)?)", radio)
        if signal and frequency:
            readings["Signal Wi-Fi"] = observation(
                None, f"{signal[1]} dBm, {frequency[1]} MHz",
                signal_dbm=int(signal[1]), frequency_mhz=float(frequency[1]),
            )
    else:
        readings["Passerelle locale"] = observation(None, "Passerelle IPv4 indisponible")

    provider = urlsplit(notify_url).hostname
    resolution = bool(command("getent", "ahosts", provider))
    readings["DNS externe"] = observation(resolution, f"{provider} {'résolu' if resolution else 'non résolu'}")
    if resolution:
        ok, detail = http_probe(notify_url, expect_client_response=True)
        readings["HTTPS externe"] = observation(ok, f"{provider} · {detail}")
    else:
        readings["HTTPS externe"] = observation(None, "Sonde suspendue pendant l’échec DNS")

    vpn = json.loads(command("netbird", "status", "--json") or "{}")
    management = vpn.get("management", {}).get("connected") is True
    signal_connected = vpn.get("signal", {}).get("connected") is True
    readings["NetBird"] = observation(
        management and signal_connected,
        f"Coordination {'connectée' if management else 'indisponible'}, "
        f"signalisation {'connectée' if signal_connected else 'indisponible'}",
    )
    try:
        vpn_addr = ipaddress.IPv4Interface(vpn.get("netbirdIp") or "").ip
    except ValueError:
        readings["Shark Cloud"] = observation(None, "Adresse NetBird indisponible")
    else:
        ok, detail = http_probe(f"http://{vpn_addr}:7440/")
        readings["Shark Cloud"] = observation(ok, detail)

    for service in load_homelab_config().get("services", []):
        name = service["name"]
        if name not in APPLICATIONS:
            continue
        if readings["Shark Cloud"]["ok"] is None:
            readings[name] = observation(None, "Adresse NetBird indisponible")
        else:
            readings[name] = observation(*http_probe(service["check"], expect_client_response=True))

    return readings


def notify(url, topic, title, message):
    code = request(url, {"topic": topic, "title": title, "message": message, "priority": 3}) if topic else None
    print(f"{title} | {message} | ntfy={code}", flush=True)
    return code is not None and 200 <= code < 300


def record(state, readings, publish):
    checked_at = now()
    state["checked_at"] = checked_at
    state["checks"] = readings
    history = state.setdefault("history", [])
    samples = state.setdefault("samples", [])
    samples.append({
        "at": checked_at,
        "router_ms": readings.get("Passerelle locale", {}).get("latency_ms"),
        "wifi_dbm": readings.get("Signal Wi-Fi", {}).get("signal_dbm"),
    })
    del samples[:-90]
    incidents = state.setdefault("incidents", {})
    for name, value in readings.items():
        ok = value["ok"]
        event = incidents.get(name)
        if ok is None:
            if event and not event["confirmed_at"]:
                incidents.pop(name)
            continue
        if ok:
            if event and event["confirmed_at"]:
                event["recoveries"] += 1
                if event["recoveries"] == THRESHOLD:
                    event["recovered_at"] = checked_at
                    history.insert(0, {"name": name, **event})
                    del history[100:]
                    print(f"Service rétabli | {name} | {checked_at}", flush=True)
                if event["recoveries"] >= THRESHOLD:
                    title = "Shark · rétabli" if event["sent"] else "Shark · incident terminé"
                    msg = f"{name} · {event['confirmed_at']} → {event['recovered_at']} · {event['detail']}"
                    if name in APPLICATIONS or publish(title, msg):
                        incidents.pop(name)
            else:
                incidents.pop(name, None)
            continue
        if not event or event.get("recovered_at"):
            event = {"failures": 0, "recoveries": 0, "confirmed_at": None,
                     "started_at": checked_at, "detail": value["detail"], "sent": False}
            incidents[name] = event
        event["recoveries"] = 0
        event["failures"] += 1
        if event["failures"] >= THRESHOLD:
            if not event["confirmed_at"]:
                event["confirmed_at"] = checked_at
                print(f"Incident détecté | {name} | {checked_at} | {value['detail']}", flush=True)
            if name not in APPLICATIONS and not event["sent"]:
                event["sent"] = publish("Shark · incident", f"{name} · {value['detail']} · {event['confirmed_at']}")


class TestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_probe(publish):
    state = {}
    name = "TEST diagnostic — service temporaire"
    # Keep the actual HTTP probe. Only the test uses a local service and shorter intervals.
    with HTTPServer(("127.0.0.1", 0), TestHandler) as server:
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}/"
            statuses = []

            def emit(title, message):
                ok = publish(title, message)
                statuses.append(ok)
                return ok

            def sample():
                record(state, {name: observation(*http_probe(url))}, emit)

            sample()
            server.shutdown()
            thread.join()
        finally:
            if thread.is_alive():
                server.shutdown()
                thread.join()
    sample()
    sample()
    with HTTPServer(("127.0.0.1", port), TestHandler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            sample()
            sample()
        finally:
            server.shutdown()
            thread.join()
    return statuses == [True, True] and not state["incidents"]


def read_state():
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return {}


def incident_view(name, event):
    return {"name": name, **{
        key: event.get(key) for key in ("started_at", "confirmed_at", "recovered_at", "detail")
    }}


def serve_request():
    operation = sys.stdin.buffer.readline(16)
    if operation == b"status\n":
        state = read_state()
        result = {
            "checked_at": state.get("checked_at"),
            "checks": state.get("checks", {}),
            "samples": state.get("samples", []),
            "active": [
                incident_view(name, event) for name, event in state.get("incidents", {}).items()
                if event.get("confirmed_at") and not event.get("recovered_at")
            ],
            "history": [incident_view(event["name"], event) for event in state.get("history", [])],
        }
    elif operation == b"probe\n":
        notify_url, _ = shark_settings()
        checks = measure(notify_url)
        result = {"checked_at": now(), "checks": checks}
    else:
        return 1
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--show", action="store_true")
    modes.add_argument("--test-probe", action="store_true")
    modes.add_argument("--serve-request", action="store_true")
    args = parser.parse_args()
    if args.serve_request:
        return serve_request()
    if args.show:
        print(STATE.read_text(), end="")
        return 0
    notify_url, topic = shark_settings()
    if urlsplit(notify_url).scheme != "https" or not urlsplit(notify_url).hostname:
        parser.error("The notification provider must have an HTTPS URL.")

    readings = None if args.test_probe else measure(notify_url)

    def publish(title, message):
        if readings is not None and readings["HTTPS externe"]["ok"] is not True:
            return False
        return notify(notify_url, topic, title, message)

    if args.test_probe:
        return 0 if test_probe(publish) else 1

    state = read_state()
    record(state, readings, publish)
    with TemporaryDirectory(dir=STATE.parent) as staging:
        temporary = Path(staging) / "status.json"
        temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        temporary.chmod(0o600)
        temporary.replace(STATE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
