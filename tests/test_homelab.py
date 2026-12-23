"""Home-lab monitoring: check rules, Docker log parsing, backups, alerts and the HTTP integrations.

Needs aiohttp and psutil, which the workspace gateway already depends on.
"""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    import homelab
except ImportError as error:  # pragma: no cover
    raise unittest.SkipTest(f"aiohttp and psutil are required: {error}")


def host(mem=40.0, temp=50.0):
    return {"mem": mem, "temp": temp}


class CheckRuleTests(unittest.TestCase):
    def checks(self, **kwargs):
        args = {"host": host(), "disks": [], "services": [], "containers": [], "backups": None}
        args.update(kwargs)
        return homelab.build_checks(**args)

    def test_everything_fine(self):
        self.assertEqual(self.checks(), [{"level": "ok", "text": "Everything is in order"}])

    def test_disk_thresholds(self):
        warn = self.checks(disks=[{"name": "Data", "mounted": True, "percent": 82}])
        crit = self.checks(disks=[{"name": "Data", "mounted": True, "percent": 95}])
        self.assertEqual(warn[0]["level"], "warn")
        self.assertEqual(crit[0]["level"], "crit")

    def test_automount_placeholder_is_not_reported_as_mounted(self):
        with tempfile.NamedTemporaryFile("w", encoding="utf-8") as table:
            table.write("systemd-1 /mnt/gone autofs rw 0 0\n"
                        "systemd-1 /mnt/here autofs rw 0 0\n"
                        "/dev/sda1 /mnt/here ext4 rw 0 0\n")
            table.flush()
            self.assertEqual(homelab.mounted_paths(table.name), {"/mnt/here"})

    def test_unmounted_disk_is_not_a_problem_by_itself(self):
        self.assertEqual(self.checks(disks=[{"name": "Data", "mounted": False}])[0]["level"], "ok")

    def test_memory_and_temperature(self):
        self.assertEqual(self.checks(host=host(mem=93))[0]["level"], "crit")
        self.assertEqual(self.checks(host=host(mem=86))[0]["level"], "warn")
        self.assertEqual(self.checks(host=host(temp=90))[0]["level"], "crit")
        self.assertEqual(self.checks(host=host(temp=None))[0]["level"], "ok")

    def test_services_and_containers(self):
        result = self.checks(services=[{"name": "Nextcloud", "up": False}, {"name": "Immich", "up": True}],
                             containers=[{"name": "db", "state": "exited", "status": "Exited (1)"}])
        texts = [item["text"] for item in result]
        self.assertTrue(any("Nextcloud" in text for text in texts))
        self.assertFalse(any("Immich" in text for text in texts))
        self.assertTrue(any("db" in text for text in texts))

    def test_stale_backup_warns_unless_one_is_running(self):
        stale = {"available": True, "last": {"age_h": 100}, "in_progress": None}
        self.assertEqual(self.checks(backups=stale)[0]["level"], "warn")
        self.assertEqual(self.checks(backups={**stale, "in_progress": {"size": 1, "age_h": 1}})[0]["level"], "ok")
        self.assertEqual(self.checks(backups={"available": False})[0]["level"], "ok")

    def test_alert_keys_ignore_changing_numbers(self):
        self.assertEqual(homelab.alert_key("Memory is high (86%)"), homelab.alert_key("Memory is high (91%)"))


class ParsingTests(unittest.TestCase):
    def test_docker_log_demultiplexing(self):
        def frame(kind, text):
            data = text.encode()
            return bytes([kind, 0, 0, 0]) + len(data).to_bytes(4, "big") + data
        raw = frame(1, "first line\n") + frame(2, "error line\n")
        self.assertEqual(homelab.demux_docker_log(raw), "first line\nerror line\n")

    def test_plain_log_is_returned_unchanged(self):
        self.assertEqual(homelab.demux_docker_log(b"plain text"), "plain text")

    def test_backups_info(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(homelab.backups_info(root / "missing")["available"], False)
            (root / "2026-11-14").mkdir()
            (root / "2026-11-15").mkdir()
            (root / "not-a-date").mkdir()
            running = root / "in-progress"
            running.mkdir()
            (running / "file").write_bytes(b"x" * 100)
            info = homelab.backups_info(root, now=time.time() + 3600)
            self.assertEqual(info["snapshots"], ["2026-11-14", "2026-11-15"])
            self.assertEqual(info["in_progress"]["size"], 100)
            self.assertGreater(info["last"]["age_h"], 0.9)

    def test_backup_age_follows_the_folder_date_not_the_modification_time(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            today = time.strftime("%Y-%m-%d")
            folder = root / today
            folder.mkdir()
            import os
            os.utime(folder, (1, 1))  # an rsync-style old modification time
            info = homelab.backups_info(root)
            self.assertLess(info["last"]["age_h"], 24)

    def test_missing_secret_file_means_not_configured(self):
        self.assertEqual(homelab.read_secret("/nonexistent/secret"), "")
        self.assertEqual(homelab.read_secret(""), "")

    def test_config_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "homelab.json"
            path.write_text(json.dumps({"name": "Lab"}))
            config = homelab.load_config(path)
        self.assertEqual(config["docker_url"], "http://127.0.0.1:2375")
        self.assertEqual(config["services"], [])


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    """The HTTP integrations run against small local servers."""

    async def asyncSetUp(self):
        self.posts = []

        async def ok(request):
            return web.json_response({"ok": True})

        async def down(request):
            return web.Response(status=503)

        async def containers(request):
            return web.json_response([
                {"Names": ["/web"], "State": "running", "Status": "Up 2 days", "Image": "nginx"},
                {"Names": ["/db"], "State": "exited", "Status": "Exited (1)", "Image": "postgres"}])

        async def logs(request):
            text = b"hello from the container\n"
            return web.Response(body=bytes([1, 0, 0, 0]) + len(text).to_bytes(4, "big") + text)

        async def restart(request):
            self.posts.append(request.match_info["name"])
            return web.Response(status=204)

        async def ntfy(request):
            self.posts.append(await request.json())
            return web.json_response({})

        async def peers(request):
            return web.json_response([{"name": "laptop", "ip": "100.64.0.2", "connected": True}])

        app = web.Application()
        app.router.add_get("/ok", ok)
        app.router.add_get("/down", down)
        app.router.add_get("/containers/json", containers)
        app.router.add_get("/containers/{name}/logs", logs)
        app.router.add_post("/containers/{name}/restart", restart)
        app.router.add_post("/ntfy", ntfy)
        app.router.add_get("/api/peers", peers)
        self.server = TestServer(app)
        await self.server.start_server()
        base = str(self.server.make_url("")).rstrip("/")
        self.base = base
        config = homelab.load_config_from_dict({
            "name": "Test", "docker_url": base, "ntfy_url": base + "/ntfy", "netbird_url": base,
            "services": [{"name": "Good", "group": "A", "check": base + "/ok", "link": base},
                         {"name": "Bad", "group": "A", "check": base + "/down", "link": base},
                         {"name": "Gone", "group": "A", "check": "http://127.0.0.1:1/", "link": base}],
            "disks": [{"name": "Root", "path": "/"}, {"name": "Nowhere", "path": "/nonexistent-mount"}]})
        self.lab = homelab.HomeLab(config, ntfy_topic="topic-123", netbird_token="token")
        await self.lab.start()

    async def asyncTearDown(self):
        await self.lab.stop()
        await self.server.close()

    async def test_collect_reports_services_containers_and_disks(self):
        data = await self.lab.collect()
        states = {item["name"]: item["up"] for item in data["services"]}
        self.assertEqual(states, {"Good": True, "Bad": False, "Gone": False})
        self.assertEqual([item["name"] for item in data["containers"]], ["web", "db"])
        self.assertTrue(data["disks"][0]["mounted"])
        self.assertFalse(data["disks"][1]["mounted"])
        texts = [item["text"] for item in data["checks"]]
        self.assertTrue(any("Bad" in text for text in texts))
        self.assertTrue(any("db" in text for text in texts))

    async def test_container_logs_and_restart(self):
        reply = await self.lab.container_logs("web")
        self.assertEqual(reply["log"], "hello from the container\n")
        await self.lab.restart_container("web")
        self.assertEqual(self.posts, ["web"])

    async def test_shark_containers_cannot_be_restarted(self):
        for name in ("shark-shark-1", "dockerproxy", "my-dockerproxy"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                await self.lab.restart_container(name)

    async def test_container_names_are_validated(self):
        for bad in ("../etc", "a b", "x;y", ""):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                await self.lab.container_logs(bad)
            with self.subTest(name=bad), self.assertRaises(ValueError):
                await self.lab.restart_container(bad)

    async def test_notification_goes_to_the_configured_topic(self):
        self.assertTrue(await self.lab.notify("Title", "Message", 4, ["tag"]))
        self.assertEqual(self.posts[0]["topic"], "topic-123")
        self.assertEqual(self.posts[0]["priority"], 4)

    async def test_notification_is_skipped_without_a_topic(self):
        self.lab.ntfy_topic = ""
        self.assertFalse(await self.lab.notify("Title", "Message"))
        self.assertEqual(self.lab.notify_status()["configured"], False)

    async def test_topic_is_masked_in_the_status(self):
        self.assertNotIn("topic-123", json.dumps(self.lab.notify_status()))

    async def test_vpn_peers(self):
        data = await self.lab.vpn()
        self.assertEqual(data["peers"][0]["name"], "laptop")
        self.lab.netbird_token = ""
        self.assertEqual(await self.lab.vpn(), {"configured": False, "peers": []})


if __name__ == "__main__":
    unittest.main()
