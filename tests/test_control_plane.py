"""Control-plane rules: quotas, size floors, validation and network and scenario guards.

These tests use an in-memory stand-in for libvirt, so they need no hypervisor.
"""

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import server  # noqa: E402
from server import APIError, Cloud  # noqa: E402


class FakeCompute:
    LAB_PREFIX = "sc-lab-"
    network = "default"

    def __init__(self):
        self.labs = {}
        self.free_ram = 30.0

    def host(self):
        return {"cores": 8, "ram": 31.0, "availableRam": self.free_ram, "disk": 450.0, "availableDisk": 400.0}

    def domains(self):
        return set()

    def active_networks(self):
        return set(self.labs)

    def lab_create(self, name, octet, internet=False):
        self.labs[self.LAB_PREFIX + name] = (octet, internet)

    def lab_delete(self, name):
        self.labs.pop(self.LAB_PREFIX + name, None)

    def snapshots(self, vm, domains):
        return []

    def backups(self, vm):
        return []

    def inspect(self, vm, domains):
        return "absent", None


class ControlPlaneTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.compute = FakeCompute()
        self.cloud = Cloud(Path(self.temp.name) / "control.sqlite3", self.compute)

    def tearDown(self):
        self.temp.cleanup()

    def create(self, name, **kwargs):
        kwargs.setdefault("preset", "nano")
        return self.cloud.submit("create", name=name, **kwargs)

    def instance(self, name):
        return next(item for item in self.cloud.overview()["instances"] if item["name"] == name)

    def assert_rejected(self, status, call, *args, **kwargs):
        with self.assertRaises(APIError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.status, status)

    # ------------------------------------------------------------ validation
    def test_names_are_validated(self):
        for bad in ("Ab", "a", "1abc", "has space", "x" * 40, None, 7):
            with self.subTest(name=bad):
                self.assert_rejected(400, self.create, bad)

    def test_unknown_size_and_system_are_rejected(self):
        self.assert_rejected(400, self.create, "web-one", preset="huge")
        self.assert_rejected(400, self.create, "web-one", os_name="beos")

    def test_duplicate_names_conflict(self):
        self.create("web-one")
        self.assert_rejected(409, self.create, "web-one")

    # ---------------------------------------------------------------- sizes
    def test_windows_sizes_are_raised_to_the_floor(self):
        self.create("win-box", os_name="windows-11")
        vm = self.instance("win-box")
        self.assertEqual((vm["cpu"], vm["ram"], vm["disk"]), (2, 4, 64))

    def test_kali_needs_a_large_enough_disk(self):
        self.create("kali-box", os_name="kali")
        self.assertGreaterEqual(self.instance("kali-box")["disk"], 30)

    def test_windows_passwords_meet_complexity_rules(self):
        result = self.create("win-pass", os_name="windows-10")
        password = result["consolePassword"]
        self.assertRegex(password, r"[A-Z]")
        self.assertRegex(password, r"[a-z]")
        self.assertRegex(password, r"\d")
        self.assertRegex(password, r"-")

    # --------------------------------------------------------------- quotas
    def test_instance_count_is_limited(self):
        for index in range(server.MAX_INSTANCES):
            self.create(f"vm-{index:02d}")
        self.assert_rejected(409, self.create, "one-more")

    def test_memory_ceiling_is_enforced(self):
        used = 0
        index = 0
        while used + 4 <= server.MAX_RAM:
            self.create(f"win-{index}", os_name="windows-10")
            used += 4
            index += 1
        self.assert_rejected(409, self.create, "win-over", os_name="windows-10")

    def test_host_memory_reserve_is_enforced(self):
        self.compute.free_ram = 2.5
        self.assert_rejected(409, self.create, "tight-vm", preset="standard")

    # ------------------------------------------------------- applications
    def test_application_needs_ubuntu(self):
        self.assert_rejected(400, self.create, "app-one", os_name="kali", blueprint="web")

    def test_unknown_application_is_rejected(self):
        self.assert_rejected(400, self.create, "app-one", blueprint="nope")

    def test_application_floor_applies(self):
        self.create("app-glpi", blueprint="glpi")
        vm = self.instance("app-glpi")
        self.assertGreaterEqual(vm["cpu"], 2)
        self.assertGreaterEqual(vm["ram"], 2)

    def test_application_needs_a_network_with_internet(self):
        self.cloud.lab_create("closed")
        self.assert_rejected(400, self.create, "app-one", blueprint="web", network="closed")
        self.cloud.lab_create("online", internet=True)
        self.create("app-two", blueprint="web", network="online")

    # ------------------------------------------------------------- networks
    def test_lab_networks_get_distinct_subnets(self):
        first = self.cloud.lab_create("alpha")
        second = self.cloud.lab_create("bravo")
        self.assertNotEqual(first["subnet"], second["subnet"])
        self.assertRegex(first["subnet"], r"^10\.77\.\d+\.0/24$")

    def test_lab_network_limit_and_duplicates(self):
        for name in ("alpha", "bravo", "delta", "gamma"):
            self.cloud.lab_create(name)
        self.assert_rejected(409, self.cloud.lab_create, "extra")
        self.assert_rejected(409, self.cloud.lab_create, "alpha")

    def test_lab_names_are_validated(self):
        for bad in ("nat", "Ab", "x", "has space", None):
            with self.subTest(name=bad):
                self.assert_rejected(400, self.cloud.lab_create, bad)

    def test_network_in_use_cannot_be_deleted(self):
        self.cloud.lab_create("alpha")
        self.create("web-one", network="alpha")
        self.assert_rejected(409, self.cloud.lab_delete, "alpha")
        self.assert_rejected(400, self.create, "web-two", network="missing")

    def test_unused_network_can_be_deleted(self):
        self.cloud.lab_create("alpha")
        self.cloud.lab_delete("alpha")
        self.assertEqual(self.cloud.labs(), [])

    # ------------------------------------------------------------ snapshots
    def test_snapshot_and_backup_names_are_validated(self):
        self.create("web-one")
        vm_id = self.instance("web-one")["id"]
        for action in ("snapshot", "restore", "snapshot-delete", "backup", "backup-restore", "backup-delete"):
            for bad in ("X", "ab", "Has Space", None, "../x"):
                with self.subTest(action=action, name=bad):
                    self.assert_rejected(400, self.cloud.submit, action, vm_id=vm_id, arg=bad)

    def test_actions_on_unknown_instances_are_404(self):
        self.assert_rejected(404, self.cloud.submit, "start", vm_id="00000000-0000-4000-8000-000000000000")

    # ------------------------------------------------------------ scenarios
    def test_scenario_names_and_catalog(self):
        self.assert_rejected(400, self.cloud.scenario_deploy, "unknown", "acme")
        self.assert_rejected(400, self.cloud.scenario_deploy, "cyber-lab", "Bad Name")

    def test_scenario_checks_capacity_before_creating_anything(self):
        self.compute.free_ram = 5
        self.assert_rejected(409, self.cloud.scenario_deploy, "ad-enterprise", "acme")
        self.assertEqual(self.cloud.scenario_list(), [])

    def test_scenario_names_cannot_collide(self):
        self.cloud.scenario_deploy("cyber-lab", "acme")
        self.assert_rejected(409, self.cloud.scenario_deploy, "cyber-lab", "acme")
        self.create("zeta-one")
        self.assert_rejected(409, self.cloud.scenario_deploy, "cyber-lab", "zeta")

    def test_running_scenario_cannot_be_deleted(self):
        ident = self.cloud.scenario_deploy("cyber-lab", "acme")["id"]
        self.assert_rejected(409, self.cloud.scenario_delete, ident)

    def test_credentials_are_shown_once(self):
        ident = self.cloud.scenario_deploy("cyber-lab", "acme")["id"]
        self.cloud.scenarios.secrets[ident] = {"acme-attacker": {"user": "kali", "password": "secret"}}
        first = self.cloud.scenario_credentials(ident)
        self.assertEqual(first["credentials"][0]["user"], "kali")
        self.assert_rejected(404, self.cloud.scenario_credentials, ident)


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cloud = Cloud(Path(self.temp.name) / "control.sqlite3", FakeCompute())

    def tearDown(self):
        self.temp.cleanup()

    def test_events_are_recorded_newest_first(self):
        self.cloud.audit("login", "first")
        self.cloud.audit("login_failed", "second")
        events = self.cloud.overview()["audit"]
        self.assertEqual([item["event"] for item in events], ["login_failed", "login"])

    def test_long_details_are_trimmed_and_history_is_bounded(self):
        self.cloud.audit("login", "x" * 1000)
        self.assertLessEqual(len(self.cloud.audit_list()[0]["detail"]), 200)
        for index in range(520):
            self.cloud.audit("login", str(index))
        with self.cloud.db() as db:
            self.assertLessEqual(db.execute("SELECT count(*) FROM audit").fetchone()[0], 501)


class GatewayWhitelistTests(unittest.TestCase):
    def setUp(self):
        text = (Path(__file__).resolve().parent.parent / "gateway.py").read_text()
        match = re.search(r'^COMPUTE_PATH = re\.compile\((r".*")\)$', text, re.M)
        self.assertIsNotNone(match, "COMPUTE_PATH not found in gateway.py")
        self.pattern = re.compile(eval(match.group(1)))  # a plain raw string literal from our own source

    def test_known_routes_pass(self):
        uid = "0123abcd-0123-4abc-8abc-0123456789ab"
        for path in ("/api/session", "/api/overview", "/api/instances", f"/api/instances/{uid}/start",
                     f"/api/instances/{uid}/snapshot-delete", f"/api/instances/{uid}/backup-restore",
                     "/api/networks", "/api/networks/cyber-lab/delete", "/api/scenarios",
                     f"/api/scenarios/{uid}/credentials", f"/api/scenarios/{uid}/delete"):
            with self.subTest(path=path):
                self.assertTrue(self.pattern.fullmatch(path))

    def test_other_routes_are_blocked(self):
        for path in ("/api/admin", "/api/instances/../session", "/api/instances/xyz/start",
                     "/api/networks/Bad_Name/delete", "/api/scenarios/1/delete", "/etc/passwd"):
            with self.subTest(path=path):
                self.assertFalse(self.pattern.fullmatch(path))


if __name__ == "__main__":
    unittest.main()
