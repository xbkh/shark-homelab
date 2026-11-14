"""Multi-instance scenarios, built from the control plane's own operations.

A scenario is a named group of instances, deployed in order by one background worker. Each step
reuses the same create, stop, start and delete operations as the console, so quotas, capacity checks
and the Operations history apply to scenarios too.
"""

import re
import time

CATALOG = {
    "cyber-lab": {
        "name": "Cybersecurity lab",
        "description": ("A Kali attacker and a deliberately vulnerable web target, DVWA and OWASP Juice Shop, on "
                        "their own network. The network is cut off from the Internet once the target is ready. "
                        "Takes about 8 minutes."),
        "members": [{"suffix": "attacker", "os": "kali"},
                    {"suffix": "target", "os": "ubuntu", "blueprint": "vulnweb"}],
    },
    "ad-enterprise": {
        "name": "Active Directory enterprise",
        "description": ("A Windows Server 2025 domain controller for lab.local with organisational units, sample "
                        "users and a Helpdesk group, plus a Windows 10 and a Windows 11 workstation joined to the "
                        "domain. Takes about 40 minutes."),
        "members": [{"suffix": "dc", "os": "windows-server-2025"},
                    {"suffix": "pc10", "os": "windows-10"}, {"suffix": "pc11", "os": "windows-11"}],
    },
}
VALID_NAME = re.compile(r"[a-z][a-z0-9-]{1,10}[a-z0-9]")
DOMAIN, NETBIOS = "lab.local", "LAB"

FOREST = """$ErrorActionPreference = 'Stop'
Install-WindowsFeature AD-Domain-Services, DNS -IncludeManagementTools | Out-Null
$pw = ConvertTo-SecureString '{password}' -AsPlainText -Force
Install-ADDSForest -DomainName '{domain}' -DomainNetbiosName '{netbios}' -SafeModeAdministratorPassword $pw -InstallDns -Force
"""

USERS = """$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory
$base = (Get-ADDomain).DistinguishedName
$domain = (Get-ADDomain).DNSRoot
foreach ($ou in 'Employees', 'Helpdesk', 'Servers', 'Workstations') {
  if (-not (Get-ADOrganizationalUnit -Filter "Name -eq '$ou'")) { New-ADOrganizationalUnit -Name $ou -Path $base -ProtectedFromAccidentalDeletion $false }
}
if (-not (Get-ADGroup -Filter "Name -eq 'Helpdesk'")) { New-ADGroup -Name 'Helpdesk' -GroupScope Global -Path "OU=Helpdesk,$base" }
$rows = @()
foreach ($u in 'alice', 'bob', 'carol') {
  if (-not (Get-ADUser -Filter "SamAccountName -eq '$u'")) {
    $p = (-join ((48..57) + (65..90) + (97..122) | Get-Random -Count 14 | ForEach-Object { [char]$_ })) + '-1aA'
    New-ADUser -Name $u -SamAccountName $u -UserPrincipalName "$u@$domain" -Path "OU=Employees,$base" -AccountPassword (ConvertTo-SecureString $p -AsPlainText -Force) -Enabled $true
    $rows += [pscustomobject]@{ user = $u; password = $p }
  }
}
Add-ADGroupMember -Identity 'Helpdesk' -Members 'bob'
New-Item -ItemType Directory -Force C:\\lab | Out-Null
$rows | Export-Csv C:\\lab\\users.csv -NoTypeInformation
icacls.exe C:\\lab\\users.csv /inheritance:r /grant 'Administrators:F' | Out-Null
'users ready'
"""

DOMAIN_CHECK = "Import-Module ActiveDirectory; (Get-ADDomain).DNSRoot"
COMPUTERS = "Import-Module ActiveDirectory; (Get-ADComputer -Filter * | ForEach-Object { $_.Name }) -join ','"


class ScenarioError(Exception):
    pass


class Scenarios:
    def __init__(self, cloud):
        self.cloud = cloud
        self.secrets = {}

    # ------------------------------------------------------------------ helpers
    def db(self):
        return self.cloud.db()

    def note(self, sid, message, status="running"):
        with self.db() as db:
            db.execute("UPDATE scenarios SET status=?, message=? WHERE id=?", (status, message[:1500], sid))

    def instance(self, vm_id):
        with self.db() as db:
            row = db.execute("SELECT * FROM instances WHERE id=?", (vm_id,)).fetchone()
        return dict(row) if row else None

    def member(self, scn, suffix, os_name, network, **options):
        name = f"{scn['name']}-{suffix}"
        result = self.cloud.submit("create", name=name, preset="standard", os_name=os_name, network=network,
                                   scenario=scn["id"], **options)
        self.secrets.setdefault(scn["id"], {})[name] = {"user": result.get("user"), "password": result.get("consolePassword")}
        return {"id": result["instance"], "name": name, "password": result.get("consolePassword")}

    def idle(self, vm_id, timeout, what):
        """Wait until no operation is queued or running on the instance, and fail if the last one failed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.db() as db:
                row = db.execute("SELECT action, status, message FROM jobs WHERE vm_id=? ORDER BY rowid DESC LIMIT 1",
                                 (vm_id,)).fetchone()
            if row is None or row["status"] == "succeeded":
                return
            if row["status"] == "failed":
                raise ScenarioError(f"{what}: {row['action']} failed: {row['message']}")
            time.sleep(3)
        raise ScenarioError(f"{what}: timed out.")

    def address(self, vm_id, timeout, what):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            vm = self.instance(vm_id)
            state, ip = self.cloud.compute.inspect(vm, self.cloud.compute.domains())
            if state == "running" and ip:
                return ip
            time.sleep(5)
        raise ScenarioError(f"{what}: no address in time.")

    def powershell(self, ip, script, timeout=900):
        return self.cloud.compute.ssh_powershell(ip, script, timeout=timeout)

    def wait_powershell(self, ip, script, timeout, what):
        """Run a script until it succeeds, tolerating the guest being busy or rebooting."""
        deadline = time.monotonic() + timeout
        last = ""
        while time.monotonic() < deadline:
            try:
                code, output = self.powershell(ip, script, timeout=120)
            except Exception as error:  # SSH timeout while the guest reboots
                code, output = 1, str(error)
            if code == 0:
                return output
            last = output
            time.sleep(15)
        raise ScenarioError(f"{what}: {last[-300:] or 'timed out'}")

    # ----------------------------------------------------------------- scenarios
    def run_cyber(self, scn):
        sid, name = scn["id"], scn["name"]
        self.note(sid, "Creating the lab network")
        self.cloud.lab_create(name, internet=True)
        target = self.member(scn, "target", "ubuntu", name, blueprint="vulnweb")
        attacker = self.member(scn, "attacker", "kali", name)
        self.note(sid, "Installing the vulnerable target with Ansible")
        self.idle(attacker["id"], 600, "Attacker")
        self.idle(target["id"], 1800, "Target")
        self.note(sid, "Cutting the lab network off from the Internet")
        for item in (attacker, target):
            self.cloud.submit("stop", vm_id=item["id"])
            self.idle(item["id"], 300, "Shutdown")
        self.cloud.lab_isolate(name)
        for item in (attacker, target):
            self.cloud.submit("start", vm_id=item["id"])
            self.idle(item["id"], 300, "Restart")
        a_ip = self.address(attacker["id"], 240, "Attacker")
        t_ip = self.address(target["id"], 240, "Target")
        return (f"Lab ready on an isolated network. Attacker {a_ip} (ssh -J shark kali@{a_ip}). "
                f"Target {t_ip}: DVWA on port 8080 and Juice Shop on port 3000.")

    def run_ad(self, scn):
        sid, name = scn["id"], scn["name"]
        self.note(sid, "Installing the Windows Server domain controller (about 12 minutes)")
        dc = self.member(scn, "dc", "windows-server-2025", "nat", options={"deploy": True})
        password = dc["password"]
        self.idle(dc["id"], 300, "Domain controller")
        ip = self.address(dc["id"], 2400, "Domain controller")
        self.wait_powershell(ip, "hostname", 1500, "Domain controller SSH")
        self.note(sid, "Promoting the server to a domain controller (about 10 minutes)")
        try:
            self.powershell(ip, FOREST.format(password=password, domain=DOMAIN, netbios=NETBIOS), timeout=1800)
        except Exception:
            pass  # the session drops when the server reboots after promotion
        self.wait_powershell(ip, DOMAIN_CHECK, 1500, "Domain services")
        self.note(sid, "Creating organisational units, users and the Helpdesk group")
        self.wait_powershell(ip, USERS, 600, "Users")
        join = {"domain": DOMAIN, "netbios": NETBIOS, "dns": ip, "password": password}
        self.note(sid, "Installing the workstations; they join the domain on first logon (about 15 minutes)")
        pcs = [self.member(scn, "pc10", "windows-10", "nat", options={"join": join}),
               self.member(scn, "pc11", "windows-11", "nat", options={"join": join})]
        for pc in pcs:
            self.idle(pc["id"], 300, pc["name"])
        wanted = {pc["name"].upper()[:15] for pc in pcs}
        deadline = time.monotonic() + 3000
        joined = set()
        while time.monotonic() < deadline and joined != wanted:
            try:
                code, output = self.powershell(ip, COMPUTERS, timeout=120)
                joined = wanted & {item.strip().upper() for item in output.split(",")}
            except Exception:
                pass
            if joined != wanted:
                time.sleep(30)
        if joined != wanted:
            raise ScenarioError("Workstations did not join the domain in time: " + ", ".join(sorted(wanted - joined)))
        return (f"Domain {DOMAIN} ready. Domain controller {ip} (ssh -J shark Administrator@{ip}). "
                f"{len(pcs)} workstations joined. Sample user passwords are in C:\\lab\\users.csv on the controller.")

    # -------------------------------------------------------------------- worker
    def work(self, stop):
        while not stop.is_set():
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM scenarios WHERE status IN ('queued','delete-queued') ORDER BY created LIMIT 1").fetchone()
                if row:
                    db.execute("UPDATE scenarios SET status=? WHERE id=?",
                               ("deleting" if row["status"] == "delete-queued" else "running", row["id"]))
            if not row:
                stop.wait(1)
                continue
            scn = dict(row)
            try:
                if row["status"] == "delete-queued":
                    self.remove(scn)
                    continue
                message = {"cyber-lab": self.run_cyber, "ad-enterprise": self.run_ad}[scn["kind"]](scn)
                self.note(scn["id"], message, "ready")
            except Exception as error:
                text = getattr(error, "message", None) or str(error) or error.__class__.__name__
                self.note(scn["id"], text[:1500], "failed")

    def remove(self, scn):
        with self.db() as db:
            members = [dict(row) for row in db.execute("SELECT id, name FROM instances WHERE scenario=?", (scn["id"],))]
        for item in members:
            self.idle(item["id"], 600, item["name"]) if self.has_active(item["id"]) else None
            self.cloud.submit("delete", vm_id=item["id"])
            self.idle(item["id"], 600, item["name"])
        with self.db() as db:
            lab = db.execute("SELECT 1 FROM networks WHERE name=?", (scn["name"],)).fetchone()
        if lab:
            self.cloud.lab_delete(scn["name"])
        self.secrets.pop(scn["id"], None)
        with self.db() as db:
            db.execute("DELETE FROM scenarios WHERE id=?", (scn["id"],))

    def has_active(self, vm_id):
        with self.db() as db:
            return db.execute("SELECT 1 FROM jobs WHERE vm_id=? AND status IN ('queued','running')", (vm_id,)).fetchone() is not None
