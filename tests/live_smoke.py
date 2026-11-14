"""Exercise instance lifecycle on an existing private Shark Cloud deployment."""

import argparse
from http.cookiejar import CookieJar
import json
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, Request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--name", default="portfolio-web")
    parser.add_argument("--leave-running", action="store_true")
    args = parser.parse_args()
    opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(args.url + path, data=data, headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=15) as result:
            return json.load(result)

    def expect_status(status, path, body=None):
        try:
            call(path, body)
        except HTTPError as error:
            if error.code == status:
                return
            raise
        raise RuntimeError(f"Expected HTTP {status} from {path}.")

    def operation(request):
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline:
            overview = call("/api/overview")
            job = next(row for row in overview["jobs"] if row["id"] == request["job"])
            if job["status"] == "failed":
                raise RuntimeError(job["message"])
            if job["status"] == "succeeded":
                print(f"{job['action']}: {job['status']} ({job['message']})", flush=True)
                return next((vm for vm in overview["instances"] if vm["id"] == request["instance"]), None)
            time.sleep(2)
        raise TimeoutError(f"Operation {request['job']} timed out.")

    expect_status(401, "/api/overview")
    assert call("/api/session", {"password": args.key_file.read_text().strip()})["authenticated"]
    expect_status(400, "/api/instances", {"name": "Invalid Name", "preset": "standard"})
    vm = operation(call("/api/instances", {"name": args.name, "preset": "standard"}))
    assert vm["state"] == "running" and vm["ip"]
    print("Private IP:", vm["ip"], flush=True)
    expect_status(409, "/api/instances", {"name": args.name, "preset": "standard"})

    prefix = "/api/instances/" + vm["id"]
    vm = operation(call(prefix + "/stop", {}))
    assert vm["state"] == "stopped"
    vm = operation(call(prefix + "/start", {}))
    assert vm["state"] == "running"
    operation(call(prefix + "/reboot", {}))
    if not args.leave_running:
        assert operation(call(prefix + "/delete", {})) is None
    call("/api/logout", {})
    expect_status(401, "/api/overview")


if __name__ == "__main__":
    main()
