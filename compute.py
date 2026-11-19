"""Bounded libvirt adapter for the private cloud control plane."""

import ipaddress
import os
from pathlib import Path
import re
import base64
import socket
from datetime import datetime
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET


OPENSSH_MSI = "https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64-v10.4.0.0.msi"


class Compute:
    uri = "qemu:///system"

    def __init__(self, storage, image, public_key, network="default"):
        self.storage = Path(storage)
        self.image = Path(image)
        self.key = Path(public_key)
        self.network = network
        self.snapshot_cache = {}

    LAB_PREFIX = "sc-lab-"
    # Dedicated key that lets the control plane configure the guests it deploys applications on.
    DEPLOY_DIR = Path("/var/lib/shark-cloud/deploy")
    BLUEPRINTS = Path(__file__).resolve().parent / "blueprints"

    @staticmethod
    def ssh_ready(ip):
        """True when the guest answers with an SSH banner."""
        try:
            with socket.create_connection((ip, 22), timeout=3) as connection:
                connection.settimeout(3)
                return connection.recv(4) == b"SSH-"
        except OSError:
            return False

    def ansible(self, ip, playbook, timeout=1500):
        """Run one bundled playbook against a freshly deployed Ubuntu guest."""
        path = self.BLUEPRINTS / playbook
        key = self.DEPLOY_DIR / "key"
        if not path.is_file() or not key.is_file():
            raise RuntimeError("The application playbook or the portal deployment key is missing.")
        home = self.DEPLOY_DIR / "home"
        home.mkdir(exist_ok=True)
        env = {**os.environ, "HOME": str(home), "ANSIBLE_HOME": str(home / "ansible"),
               "ANSIBLE_LOCAL_TEMP": str(home / "tmp"), "ANSIBLE_NOCOLOR": "1", "LC_ALL": "C.UTF-8",
               # New guests have unknown host keys and DHCP reuses addresses, so do not pin them.
               "ANSIBLE_SSH_ARGS": "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=20"}
        command = ["ansible-playbook", "-i", f"{ip},", "-u", "ubuntu", "--private-key", str(key),
                   "-e", "ansible_python_interpreter=/usr/bin/python3", str(path)]
        output = ""
        for attempt in range(4):
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=env, cwd=str(home))
            output = (result.stdout + result.stderr).strip()
            if result.returncode == 0:
                return
            # The key can land a few seconds after sshd starts, so retry only connection failures.
            if "UNREACHABLE" not in output or "FAILED!" in output:
                break
            time.sleep(20)
        lines = [line for line in output.splitlines() if line.strip()]
        raise RuntimeError("Ansible failed: " + " | ".join(lines[-6:])[-1500:])

    def libvirt_network(self, name):
        """Libvirt network behind a portal network name; "nat" is the shared NAT network."""
        return self.network if name in (None, "", "nat") else self.LAB_PREFIX + name

    def active_networks(self):
        return set(self.virsh("net-list", "--name").split())

    def ensure_network(self, libvirt_name):
        if libvirt_name not in self.active_networks():
            self.virsh("net-start", libvirt_name)

    def lab_xml(self, name, octet, internet, uuid=None):
        forward = "<forward mode='nat'/>" if internet else ""
        # Redefining an existing network must repeat its UUID, or libvirt refuses the definition.
        identity = f"<uuid>{uuid}</uuid>" if uuid else ""
        return (f"<network><name>{self.LAB_PREFIX}{name}</name>{identity}{forward}"
                f"<bridge name='vbr-lab{octet}' stp='on' delay='0'/>"
                f"<ip address='10.77.{octet}.1' netmask='255.255.255.0'><dhcp>"
                f"<range start='10.77.{octet}.10' end='10.77.{octet}.200'/></dhcp></ip></network>")

    def lab_define(self, xml):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "network.xml"
            path.write_text(xml)
            self.virsh("net-define", str(path))

    def lab_create(self, name, octet, internet=False):
        """Define and start a private network. Without NAT forwarding its guests cannot leave it."""
        self.lab_define(self.lab_xml(name, octet, internet))
        try:
            self.virsh("net-start", self.LAB_PREFIX + name)
        except RuntimeError:
            self.virsh("net-undefine", self.LAB_PREFIX + name)
            raise

    def lab_isolate(self, name, octet):
        """Remove Internet access from a lab network. Guests must be stopped, then started again."""
        libvirt_name = self.LAB_PREFIX + name
        self.lab_define(self.lab_xml(name, octet, False, self.virsh("net-uuid", libvirt_name)))
        if libvirt_name in self.active_networks():
            self.virsh("net-destroy", libvirt_name)
        self.virsh("net-start", libvirt_name)

    def ssh_powershell(self, ip, script, user="Administrator", timeout=900):
        """Run a PowerShell script on a Windows guest over SSH with the portal's deployment key."""
        key = self.DEPLOY_DIR / "key"
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        if len(encoded) > 7000:
            raise RuntimeError("The script is too long to send as one command.")
        result = subprocess.run(
            ["ssh", "-F", "/dev/null", "-i", str(key), "-o", "StrictHostKeyChecking=no",
             "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20", "-o", "BatchMode=yes",
             "-o", "ServerAliveInterval=15", f"{user}@{ip}",
             "powershell -NoProfile -NonInteractive -EncodedCommand " + encoded],
            capture_output=True, text=True, timeout=timeout)
        return result.returncode, (result.stdout + result.stderr).strip()

    def lab_delete(self, name):
        libvirt_name = self.LAB_PREFIX + name
        if libvirt_name in self.active_networks():
            self.virsh("net-destroy", libvirt_name)
        self.virsh("net-undefine", libvirt_name)

    def virsh(self, *args):
        return self.run("virsh", "--connect", self.uri, *args)

    @staticmethod
    def run(*args, timeout=75):
        result = subprocess.run(
            args, check=False, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "LC_ALL": "C"},
        )
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout).strip()[-1800:])
        return result.stdout.strip()

    def domains(self):
        return set(self.virsh("list", "--all", "--uuid").split())

    def inspect(self, vm, domains):
        if vm["id"] not in domains:
            return "absent", None
        state = self.virsh("domstate", vm["id"]).splitlines()[0]
        if state != "running":
            return {"shut off": "stopped", "paused": "paused"}.get(state, state), None
        xml = ET.fromstring(self.virsh("dumpxml", vm["id"]))
        if isinstance(vm, dict):
            vm["graphics"] = xml.find("./devices/graphics[@type='vnc']/listen[@type='none']") is not None
        mac = xml.find("./devices/interface/mac")
        if mac is None:
            return "running", None
        output = self.virsh("net-dhcp-leases", self.libvirt_network(vm.get("network")), mac.attrib["address"])
        for field in output.split():
            try:
                address = ipaddress.ip_interface(field)
            except ValueError:
                continue
            if address.version == 4 and "/" in field:
                return "running", str(address.ip)
        return "running", None

    # Base images live next to the Ubuntu image in one read-only directory.
    LINUX = {
        "ubuntu": {"user": "ubuntu", "osinfo": "ubuntu24.04", "base": None},
        "kali": {"user": "kali", "osinfo": "debian12", "base": "kali-2026.3.qcow2", "netplan_per_boot": True},
    }
    # Windows guests install unattended from an ISO. "index" is the edition inside the image,
    # "uefi" selects UEFI with Secure Boot and a virtual TPM (needed by Windows 11).
    WINDOWS = {
        "windows-server-2025": {"iso": "windows-server-2025-eval.iso", "index": 2, "osinfo": "win2k25", "lang": "en-US",
                                "uefi": False, "user": "Administrator", "key": None},
        "windows-10": {"iso": "windows-10.iso", "index": 6, "osinfo": "win10", "lang": "en-GB",
                       "uefi": False, "user": "admin", "key": "W269N-WFGWX-YVC9B-4J6C9-T83GX"},
        "windows-11": {"iso": "windows-11.iso", "index": 6, "osinfo": "win11", "lang": "en-GB",
                       "uefi": True, "user": "admin", "key": "W269N-WFGWX-YVC9B-4J6C9-T83GX"},
    }

    def create(self, vm, log):
        ident = vm["id"]
        if ident in self.domains():
            raise RuntimeError("A domain already exists for this instance.")
        key = self.key.read_text().strip()
        if not re.fullmatch(r"(ssh-ed25519|ssh-rsa) [A-Za-z0-9+/=]+(?: [^\r\n]*)?", key):
            raise RuntimeError("The operator SSH public key is missing or invalid.")
        # Discard the optional key comment before putting it in YAML or XML.
        key = " ".join(key.split()[:2])
        os_name = vm.get("os", "ubuntu")
        if os_name in self.WINDOWS:
            return self.create_windows(vm, key, log)
        if os_name not in self.LINUX:
            raise RuntimeError("Unknown operating system.")
        profile = self.LINUX[os_name]
        base = self.image if profile["base"] is None else self.image.parent / profile["base"]
        if not base.is_file():
            raise RuntimeError(f"The base image for {os_name} is not installed on the host.")
        path = self.storage / ident
        path.mkdir(exist_ok=False)
        # The service umask protects its state, but QEMU runs as a separate user.
        path.chmod(0o711)
        disk, seed = path / "disk.qcow2", path / "seed.iso"
        log("Preparing the copy-on-write volume")
        self.run("qemu-img", "create", "-f", "qcow2", "-F", "qcow2",
                 "-b", str(base), str(disk), f"{vm['disk']}G")
        log("Generating the cloud-init seed")
        with tempfile.TemporaryDirectory() as temp:
            user = Path(temp) / "user-data"
            meta = Path(temp) / "meta-data"
            deploy = ""
            if vm.get("blueprint"):
                pub = self.DEPLOY_DIR / "key.pub"
                if not pub.is_file():
                    raise RuntimeError("The portal deployment key is missing.")
                deploy = f"  - {' '.join(pub.read_text().split()[:2])}\n"
            password_hash = vm.get("console_password_hash")
            console = ""
            if password_hash:
                if not re.fullmatch(r"\$6\$[A-Za-z0-9./$]+", password_hash):
                    raise RuntimeError("Invalid console password hash.")
                console = (
                    "chpasswd:\n  expire: false\n  users:\n"
                    f"    - {{name: {profile['user']}, password: '{password_hash}', type: hash}}\n"
                )
            # Kali's cloud image does not bring eth0 up after a cold boot, so reapply netplan on every boot.
            extra = ("write_files:\n  - path: /var/lib/cloud/scripts/per-boot/10-netplan\n    permissions: '0755'\n"
                     "    content: |\n      #!/bin/sh\n      netplan apply\n") if profile.get("netplan_per_boot") else ""
            user.write_text(
                f"#cloud-config\nhostname: {vm['name']}\nmanage_etc_hosts: true\n"
                "ssh_pwauth: false\ndisable_root: true\nssh_authorized_keys:\n"
                f"  - {key}\n" + deploy + console + extra
            )
            meta.write_text(f"instance-id: {ident}\nlocal-hostname: {vm['name']}\n")
            self.run("cloud-localds", str(seed), str(user), str(meta))
        seed.chmod(0o644)
        log("Starting the guest with KVM")
        net = self.libvirt_network(vm.get("network"))
        self.ensure_network(net)
        self.run(
            "virt-install", "--connect", self.uri, "--uuid", ident,
            "--name", "sc-" + vm["name"], "--memory", str(vm["ram"] * 1024),
            "--vcpus", str(vm["cpu"]), "--virt-type", "kvm", "--import",
            "--osinfo", profile["osinfo"], "--network", f"network={net}",
            "--disk", f"path={disk},format=qcow2,bus=virtio",
            "--disk", f"path={seed},device=cdrom,readonly=on",
            "--graphics", "vnc,listen=none", "--noautoconsole", "--wait", "0",
        )

    @staticmethod
    def setup_script(keys, join=None):
        """PowerShell run once at first logon: remote access, OpenSSH, operator keys and optional domain join."""
        for key in keys:
            if not re.fullmatch(r"(ssh-ed25519|ssh-rsa) [A-Za-z0-9+/=]+", key):
                raise RuntimeError("Invalid SSH public key.")
        key_list = ", ".join(f"'{key}'" for key in keys)
        lines = [
            "Start-Transcript -Path C:\\Windows\\Temp\\shark-setup.log -Force | Out-Null",
            "Set-ItemProperty -Path 'HKLM:\\System\\CurrentControlSet\\Control\\Terminal Server' -Name fDenyTSConnections -Value 0",
            "Enable-NetFirewallRule -DisplayGroup 'Remote Desktop'",
            # OpenSSH ships with Windows Server 2025. Windows 10 and 11 get Microsoft's signed package from its
            # GitHub release; the optional-feature download, which can hang, is only a bounded fallback.
            "if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) { try {",
            "  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
            f"  $msi = Join-Path $env:TEMP 'OpenSSH-Win64.msi'; Invoke-WebRequest -UseBasicParsing -TimeoutSec 180 -Uri '{OPENSSH_MSI}' -OutFile $msi",
            "  $sig = Get-AuthenticodeSignature $msi",
            "  if ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'Microsoft') { Start-Process msiexec.exe -ArgumentList '/i', $msi, '/qn', 'ADDLOCAL=Server' -Wait }",
            "} catch { } }",
            "if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {",
            "  $job = Start-Job { Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0 }",
            "  if (-not (Wait-Job $job -Timeout 240)) { Stop-Job $job } }",
            "if (Get-Service sshd -ErrorAction SilentlyContinue) {",
            "  Set-Service sshd -StartupType Automatic; Start-Service sshd",
            "  if (-not (Get-NetFirewallRule -Name sshd -ErrorAction SilentlyContinue)) { New-NetFirewallRule -Name sshd -DisplayName 'OpenSSH Server' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null } }",
            "New-Item -ItemType Directory -Force C:\\ProgramData\\ssh | Out-Null",
            f"Set-Content -Path C:\\ProgramData\\ssh\\administrators_authorized_keys -Value @({key_list}) -Encoding ascii",
            "icacls.exe C:\\ProgramData\\ssh\\administrators_authorized_keys /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null",
            "Remove-Item -Force -ErrorAction SilentlyContinue C:\\Windows\\Panther\\unattend.xml, C:\\Windows\\Panther\\UnattendGC\\*.xml",
        ]
        if join:
            for field in ("domain", "netbios", "dns", "password"):
                if not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", join[field]):
                    raise RuntimeError("Invalid domain join settings.")
            lines += [
                f"$dns = '{join['dns']}'",
                "Get-NetAdapter | Where-Object Status -eq 'Up' | ForEach-Object { Set-DnsClientServerAddress -InterfaceIndex $_.ifIndex -ServerAddresses $dns }",
                f"$cred = New-Object System.Management.Automation.PSCredential('{join['netbios']}\\Administrator', (ConvertTo-SecureString '{join['password']}' -AsPlainText -Force))",
                f"for ($i = 0; $i -lt 40; $i++) {{ try {{ Add-Computer -DomainName '{join['domain']}' -Credential $cred -ErrorAction Stop; Restart-Computer -Force; break }} catch {{ Start-Sleep -Seconds 30 }} }}",
            ]
        lines.append("Stop-Transcript")
        return "\n".join(lines) + "\n"

    @staticmethod
    def unattend(name, password, key, profile):
        """Answer file for an unattended Windows install with one NTFS system volume."""
        if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", password):
            raise RuntimeError("Invalid Windows password.")
        computer = re.sub(r"[^A-Za-z0-9-]", "", name)[:15] or "WINHOST"
        user = profile["user"]
        # Windows limits one command line to 1024 characters, so the long setup lives in a script on the
        # configuration disk and this single command finds and runs it.
        first_logon = (
            '<SynchronousCommand wcm:action="add"><Order>1</Order><CommandLine>'
            "powershell.exe -NoProfile -ExecutionPolicy Bypass -Command &quot;"
            "$s = Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root 'shark-setup.ps1' } "
            "| Where-Object { Test-Path $_ } | Select-Object -First 1; "
            "if ($s) { Invoke-Expression (Get-Content -Raw -LiteralPath $s) }&quot;"
            "</CommandLine></SynchronousCommand>")
        if profile["uefi"]:
            partitions = (
                '<CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>200</Size></CreatePartition>'
                '<CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>'
                '<CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>')
            modify = (
                '<ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>'
                '<ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID></ModifyPartition>'
                '<ModifyPartition wcm:action="add"><Order>3</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>')
            target = 3
        else:
            partitions = '<CreatePartition wcm:action="add"><Order>1</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>'
            modify = ('<ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>NTFS</Format>'
                      '<Label>Windows</Label><Letter>C</Letter><Active>true</Active></ModifyPartition>')
            target = 1
        product_key = (f"<ProductKey><Key>{profile['key']}</Key><WillShowUI>OnError</WillShowUI></ProductKey>"
                       if profile["key"] else "")
        # Windows 11 setup checks the TPM and Secure Boot; the guest has both, the bypass is a safety net.
        bypass = "".join(
            f'<RunSynchronousCommand wcm:action="add"><Order>{n}</Order><Path>reg.exe add HKLM\\SYSTEM\\Setup\\LabConfig '
            f'/v {value} /t REG_DWORD /d 1 /f</Path></RunSynchronousCommand>'
            for n, value in enumerate(("BypassTPMCheck", "BypassSecureBootCheck", "BypassRAMCheck"), 1)
        ) if profile["uefi"] else ""
        run_sync = f"<RunSynchronous>{bypass}</RunSynchronous>" if bypass else ""
        if user == "Administrator":
            accounts = (f"<UserAccounts><AdministratorPassword><Value>{password}</Value>"
                        "<PlainText>true</PlainText></AdministratorPassword></UserAccounts>")
        else:
            accounts = ('<UserAccounts><LocalAccounts><LocalAccount wcm:action="add">'
                        f"<Name>{user}</Name><Group>Administrators</Group><DisplayName>{user}</DisplayName>"
                        f"<Password><Value>{password}</Value><PlainText>true</PlainText></Password>"
                        "</LocalAccount></LocalAccounts></UserAccounts>")
        return f"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <SetupUILanguage><UILanguage>{profile['lang']}</UILanguage></SetupUILanguage>
      <InputLocale>fr-CH</InputLocale><SystemLocale>{profile['lang']}</SystemLocale><UILanguage>{profile['lang']}</UILanguage><UserLocale>fr-CH</UserLocale>
    </component>
    <component name="Microsoft-Windows-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      {run_sync}
      <DiskConfiguration><Disk wcm:action="add"><DiskID>0</DiskID><WillWipeDisk>true</WillWipeDisk>
        <CreatePartitions>{partitions}</CreatePartitions>
        <ModifyPartitions>{modify}</ModifyPartitions>
      </Disk></DiskConfiguration>
      <ImageInstall><OSImage><InstallFrom><MetaData wcm:action="add"><Key>/IMAGE/INDEX</Key><Value>{profile['index']}</Value></MetaData></InstallFrom>
        <InstallTo><DiskID>0</DiskID><PartitionID>{target}</PartitionID></InstallTo></OSImage></ImageInstall>
      <UserData>{product_key}<AcceptEula>true</AcceptEula></UserData>
    </component>
  </settings>
  <settings pass="specialize">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <ComputerName>{computer}</ComputerName><TimeZone>W. Europe Standard Time</TimeZone>
    </component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <OOBE><HideEULAPage>true</HideEULAPage><HideLocalAccountScreen>true</HideLocalAccountScreen><HideOnlineAccountScreens>true</HideOnlineAccountScreens><HideWirelessSetupInOOBE>true</HideWirelessSetupInOOBE><ProtectYourPC>3</ProtectYourPC><SkipMachineOOBE>true</SkipMachineOOBE><SkipUserOOBE>true</SkipUserOOBE></OOBE>
      {accounts}
      <AutoLogon><Enabled>true</Enabled><LogonCount>1</LogonCount><Username>{user}</Username><Password><Value>{password}</Value><PlainText>true</PlainText></Password></AutoLogon>
      <FirstLogonCommands>{first_logon}</FirstLogonCommands>
    </component>
  </settings>
</unattend>
"""

    def create_windows(self, vm, key, log):
        ident = vm["id"]
        profile = self.WINDOWS[vm["os"]]
        iso = self.image.parent / profile["iso"]
        if not iso.is_file():
            raise RuntimeError("The installation media for this Windows version is not installed on the host.")
        path = self.storage / ident
        path.mkdir(exist_ok=False)
        path.chmod(0o711)
        disk, seed = path / "disk.qcow2", path / "seed.iso"
        log("Preparing an empty volume")
        self.run("qemu-img", "create", "-f", "qcow2", str(disk), f"{vm['disk']}G")
        log("Generating the unattended answer file")
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "Autounattend.xml").write_text(
                self.unattend(vm["name"], vm["windows_password"], key, profile))
            options = vm.get("options") or {}
            keys = [key]
            if options.get("deploy") and (self.DEPLOY_DIR / "key.pub").is_file():
                keys.append(" ".join((self.DEPLOY_DIR / "key.pub").read_text().split()[:2]))
            (Path(temp) / "shark-setup.ps1").write_text(self.setup_script(keys, options.get("join")))
            self.run("genisoimage", "-quiet", "-J", "-r", "-V", "UNATTEND", "-o", str(seed), temp)
        seed.chmod(0o644)
        log("Starting Windows setup with KVM")
        net = self.libvirt_network(vm.get("network"))
        self.ensure_network(net)
        command = [
            "virt-install", "--connect", self.uri, "--uuid", ident,
            "--name", "sc-" + vm["name"], "--memory", str(vm["ram"] * 1024),
            "--vcpus", str(vm["cpu"]), "--virt-type", "kvm", "--import",
            "--osinfo", profile["osinfo"], "--network", f"network={net},model=e1000e",
            "--disk", f"path={disk},format=qcow2,bus=sata",
            "--disk", f"path={iso},device=cdrom,bus=sata,readonly=on",
            "--disk", f"path={seed},device=cdrom,bus=sata,readonly=on",
            "--video", "model.type=vga", "--graphics", "vnc,listen=none",
            "--noautoconsole", "--wait", "0",
        ]
        if profile["uefi"]:
            command += ["--boot", "uefi,firmware.feature0.name=secure-boot,firmware.feature0.enabled=yes,"
                                  "firmware.feature1.name=enrolled-keys,firmware.feature1.enabled=yes,hd,cdrom",
                        "--tpm", "backend.type=emulator,backend.version=2.0,model=tpm-crb"]
        else:
            command += ["--boot", "hd,cdrom"]
        self.run(*command)
        if profile["uefi"]:
            # The UEFI install media asks to press a key before booting from the DVD.
            log("Confirming the boot-from-DVD prompt")
            for _ in range(20):
                time.sleep(1)
                subprocess.run(["virsh", "--connect", self.uri, "send-key", ident, "KEY_SPACE"],
                               check=False, capture_output=True, timeout=10)

    SNAPSHOT_NAME = re.compile(r"[a-z][a-z0-9-]{1,28}[a-z0-9]")
    MAX_SNAPSHOTS = 5

    def snapshots(self, vm, domains):
        """Snapshots of one guest, cached for a few seconds because the overview is polled."""
        if vm["id"] not in domains:
            return []
        cached = self.snapshot_cache.get(vm["id"])
        if cached and time.monotonic() - cached[0] < 30:
            return cached[1]
        rows = []
        for line in self.virsh("snapshot-list", vm["id"]).splitlines()[2:]:
            parts = line.split()
            if len(parts) >= 5:
                rows.append({"name": parts[0], "created": f"{parts[1]} {parts[2]}", "state": parts[-1]})
        self.snapshot_cache[vm["id"]] = (time.monotonic(), rows)
        return rows

    def stats(self):
        """CPU time and memory of every running domain, keyed by libvirt name."""
        result, current = {}, None
        for line in self.virsh("domstats", "--cpu-total", "--balloon").splitlines():
            line = line.strip()
            if line.startswith("Domain:"):
                current = line.split("'")[1]
                result[current] = {}
            elif current and "=" in line:
                key, value = line.split("=", 1)
                result[current][key] = value
        return result

    MAX_BACKUPS = 3

    def backup_dir(self, vm):
        return self.storage / "backups" / vm["id"]

    def backups(self, vm):
        """Backups of one guest: standalone qcow2 files named after the backup."""
        folder = self.backup_dir(vm)
        rows = []
        if folder.is_dir():
            for path in sorted(folder.glob("*.qcow2")):
                info = path.stat()
                rows.append({"name": path.stem, "size": round(info.st_blocks * 512 / 1024**3, 2),
                             "created": datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M:%S")})
        return rows

    def main_disk(self, ident):
        """Libvirt target name of the writable system disk of a guest."""
        xml = ET.fromstring(self.virsh("dumpxml", ident))
        for disk in xml.findall("./devices/disk[@device='disk']/target"):
            return disk.attrib["dev"]
        raise RuntimeError("The guest has no system disk.")

    def backup_action(self, vm, action, name, log):
        ident = vm["id"]
        if not isinstance(name, str) or not self.SNAPSHOT_NAME.fullmatch(name):
            raise RuntimeError("Use 3–30 lowercase letters, numbers or hyphens for the backup name.")
        folder = self.backup_dir(vm)
        target = folder / f"{name}.qcow2"
        existing = {row["name"] for row in self.backups(vm)}
        disk = self.storage / ident / "disk.qcow2"
        state = self.inspect(vm, self.domains())[0]
        if action == "backup-delete":
            if name not in existing:
                raise RuntimeError("This backup does not exist.")
            target.unlink()
            if not any(folder.iterdir()):
                folder.rmdir()
            return
        if action == "backup-restore":
            if state != "stopped":
                raise RuntimeError("Stop the instance before restoring a backup.")
            if name not in existing:
                raise RuntimeError("This backup does not exist.")
            log("Rebuilding the disk from the backup")
            staging = disk.with_suffix(".restore")
            try:
                self.run("qemu-img", "convert", "-O", "qcow2", str(target), str(staging), timeout=3600)
                # Snapshots lived inside the old disk, so their records no longer match.
                for row in self.virsh("snapshot-list", ident, "--name").split():
                    self.virsh("snapshot-delete", ident, row, "--metadata")
                self.snapshot_cache.pop(ident, None)
                os.replace(staging, disk)
            finally:
                staging.unlink(missing_ok=True)
            return
        # action == "backup"
        if name in existing:
            raise RuntimeError("A backup with this name already exists.")
        if len(existing) >= self.MAX_BACKUPS:
            raise RuntimeError(f"Keep at most {self.MAX_BACKUPS} backups per instance. Delete one first.")
        if state not in ("running", "stopped"):
            raise RuntimeError("A backup needs a running or stopped instance.")
        device = self.main_disk(ident)
        used = 0
        for line in self.virsh("domblkinfo", ident, device).splitlines():
            if line.startswith("Allocation:"):
                used = int(line.split()[1]) / 1024**3
        if self.host()["availableDisk"] < used + 5:
            raise RuntimeError("Insufficient free storage on the host for this backup.")
        folder.mkdir(parents=True, exist_ok=True)
        # The service umask is private, but QEMU must reach the folder during a live backup.
        folder.chmod(0o711)
        log("Copying the disk" if state == "stopped" else "Backing up the running guest")
        try:
            if state == "stopped":
                self.run("qemu-img", "convert", "-O", "qcow2", str(disk), str(target), timeout=3600)
            else:
                # The service creates the file so it stays readable by the service after the job.
                self.run("qemu-img", "create", "-q", "-f", "qcow2", str(target), f"{vm['disk']}G")
                with tempfile.TemporaryDirectory() as temp:
                    xml = Path(temp) / "backup.xml"
                    xml.write_text(
                        "<domainbackup mode='push'><disks>"
                        f"<disk name='{device}' backup='yes' type='file'><target file='{target}'/>"
                        "<driver type='qcow2'/></disk></disks></domainbackup>")
                    self.virsh("backup-begin", ident, str(xml), "--reuse-external")
                deadline = time.monotonic() + 3600
                while time.monotonic() < deadline:
                    if "None" in self.virsh("domjobinfo", ident):
                        break
                    time.sleep(2)
                else:
                    raise RuntimeError("The backup did not finish in one hour.")
                if "Completed" not in self.virsh("domjobinfo", ident, "--completed"):
                    raise RuntimeError("Libvirt reports that the backup did not complete.")
            target.chmod(0o600)
        except Exception:
            target.unlink(missing_ok=True)
            raise

    def snapshot_action(self, vm, action, name):
        ident = vm["id"]
        if not isinstance(name, str) or not self.SNAPSHOT_NAME.fullmatch(name):
            raise RuntimeError("Use 3–30 lowercase letters, numbers or hyphens for the snapshot name.")
        existing = {row["name"] for row in self.snapshots(vm, self.domains())}
        # Saving the memory of a large guest can take a while, so allow more time than other calls.
        run = lambda *args: self.run("virsh", "--connect", self.uri, *args, timeout=900)
        self.snapshot_cache.pop(ident, None)
        if action == "snapshot":
            if name in existing:
                raise RuntimeError("A snapshot with this name already exists.")
            if len(existing) >= self.MAX_SNAPSHOTS:
                raise RuntimeError(f"Keep at most {self.MAX_SNAPSHOTS} snapshots per instance. Delete one first.")
            run("snapshot-create-as", ident, name, "--atomic")
        elif name not in existing:
            raise RuntimeError("This snapshot does not exist.")
        elif action == "restore":
            run("snapshot-revert", ident, name)
        else:
            run("snapshot-delete", ident, name)

    def action(self, vm, action, log, arg=None):
        ident = vm["id"]
        domains = self.domains()
        state, _ = self.inspect(vm, domains)
        if action in ("backup", "backup-restore", "backup-delete"):
            log({"backup": "Creating the backup", "backup-restore": "Restoring the backup",
                 "backup-delete": "Deleting the backup"}[action])
            return self.backup_action(vm, action, arg, log)
        if action in ("snapshot", "restore", "snapshot-delete"):
            if ident not in domains:
                raise RuntimeError("The instance has no domain.")
            log({"snapshot": "Creating the snapshot", "restore": "Restoring the snapshot",
                 "snapshot-delete": "Deleting the snapshot"}[action])
            try:
                return self.snapshot_action(vm, action, arg)
            finally:
                self.snapshot_cache.pop(ident, None)
        if action == "delete":
            if ident in domains:
                if state != "stopped":
                    log("Powering off the instance")
                    self.virsh("destroy", ident)
                self.virsh("undefine", ident, "--nvram", "--tpm", "--snapshots-metadata")
            folder = self.backup_dir(vm)
            if folder.exists():
                for backup in folder.iterdir():
                    backup.unlink()
                folder.rmdir()
            path = self.storage / ident
            if path.exists():
                for filename in ("seed.iso", "disk.qcow2"):
                    (path / filename).unlink(missing_ok=True)
                path.rmdir()
            return
        if action == "start" and state == "stopped":
            self.ensure_network(self.libvirt_network(vm.get("network")))
            self.virsh("start", ident)
        elif action == "stop" and state == "running":
            self.virsh("shutdown", ident)
        elif action == "reboot" and state == "running":
            self.virsh("reboot", ident)
        else:
            raise RuntimeError(f"{action.capitalize()} is unavailable while the instance is {state}.")

    def host(self):
        info = dict(line.split(":", 1) for line in self.virsh("nodeinfo").splitlines() if ":" in line)
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            if key in ("MemTotal", "MemAvailable"):
                mem[key] = int(value.split()[0]) / 1024 / 1024
        stat = os.statvfs(self.storage)
        return {
            "cores": int(info["CPU(s)"]),
            "ram": round(mem["MemTotal"], 1),
            "availableRam": round(mem["MemAvailable"], 1),
            "disk": round(stat.f_blocks * stat.f_frsize / 1024**3, 1),
            "availableDisk": round(stat.f_bavail * stat.f_frsize / 1024**3, 1),
        }
