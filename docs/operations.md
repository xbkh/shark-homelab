# Deployment and operations

## Host setup

Use a Linux host with KVM enabled, an active libvirt system connection and an active libvirt network named `default`. Install QEMU, libvirt, virt-install, cloud-image-utils, OpenSSL, GPG verification tools and Python 3. Keep access to the host via SSH.

Download the official Ubuntu Server 24.04 amd64 cloud image and the matching `SHA256SUMS` and `SHA256SUMS.gpg` into one directory. Use the distribution-provided Ubuntu cloud image keyring at `/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg`. Select a private VPN address assigned to the host, or use `127.0.0.1` and an SSH local port forward.

```sh
sudo bash deploy/install.sh /path/to/image-cache /path/to/operator.pub 127.0.0.1
```

The installer verifies the signed checksum, installs the service and generates an operator access key on first install. With a loopback binding, open the console on port 7440 on the host or forward it with `ssh -L 7440:127.0.0.1:7440 <host>`.

## Enable the unified workspace

Install `python3-aiohttp`, `python3-libvirt`, `novnc` and `libjs-xterm` on the host. The original Shark service should already be running and its environment file must contain its operator password.

```sh
sudo bash deploy/enable-workspace.sh http://<vpn-ip>:7070 /path/to/shark/.env
```

The gateway takes port 7440 on the private interface and the compute API moves to loopback port 7441. The gateway stores the monitoring credential in a service-owned file with mode 0400. If the legacy password changes, rerun the enable script. Monitoring requests use fixed read-only routes and the API is unavailable to an anonymous browser. The original Shark address remains available for its container controls and notification settings.

To roll back the unified entry point, stop and disable `shark-cloud-gateway.service`, restore `/etc/shark-cloud/config.before-workspace` to `/etc/shark-cloud/config` with root ownership and mode 0600, and restart `shark-cloud.service`. The guest disks and inventory are separate from the application release.

## Enable Monitoring and Maintenance

Install `smartmontools`, `python3-apt` and `iw` on the Ubuntu host with NetBird. The legacy Shark stack must have its operator-owned environment file and sibling `config.json`; use the same environment file as the unified workspace setup.

```sh
sudo bash deploy/enable-observability.sh /path/to/shark/.env
```

Monitoring checks local routing, the router, Wi-Fi, DNS, external HTTPS, NetBird and application reachability. It keeps 90 scheduled network samples and the 100 latest resolved incidents. The gateway talks to the collector through a private local socket. On-demand checks do not modify the incident record or send notifications.

Maintenance reads mounted storage, NVMe SMART health, available APT updates and recent package transactions. Ubuntu's restart flag appears in the report. A timer updates the report every 15 minutes. The gateway can read the result and cannot change packages or reboot the host through this page.

Check the collectors with `systemctl list-timers shark-diagnostics.timer shark-maintenance.timer` and inspect their logs with `journalctl -u shark-diagnostics.service -u shark-maintenance.service`. Keep an external heartbeat check for full host outages.

## Versioned portfolio previews

Use Bash, Git and Node.js to build from a committed revision and Python 3 to serve the result. Choose a directory dedicated to previews, outside the private deployment.

```sh
bash deploy/preview-release.sh /tmp/shark-preview HEAD
python3 -m http.server 8080 --bind 127.0.0.1 --directory /tmp/shark-preview/current
```

A preview contains the portfolio demo with simulated data and a `release.json` file identifying the commit. The script checks assets and JavaScript before activating a release. A failed check leaves `current` pointing to its previous commit. To roll back, run the same command with the desired older commit. The per-commit directories keep each verified build available for inspection.

## Browser consoles

Choose noVNC or Serial next to a running managed guest. New guests have a local `ubuntu` password shown once at creation. Store it securely. SSH authentication continues to use the operator public key. Older guests can have a serial screen but may lack a local password. Only guests with the supported graphics device have a noVNC button.

The gateway checks the operator session, exact WebSocket origin, managed guest ID and running state. It permits one console per VM, caps the session at 30 minutes and closes it on logout. Session open and close events are logged without keystrokes. Log out inside the guest before disconnecting its console. Use a trusted private VPN or a trusted HTTPS reverse proxy when moving the application beyond the original deployment. The present deployment uses the encrypted VPN transport with HTTP within the tunnel.

## Operator access

Read the access key locally on the host with `sudo cat /etc/shark-cloud/access-key`. Use it on the private console and keep it out of source control. The browser session expires after eight hours and is revoked when the service restarts. Guest SSH uses the supplied public key. Connect to a guest with `ssh -J <host> ubuntu@<private-ip>`.

The application binds to the selected VPN or loopback address and uses HTTP inside that transport. Do not forward port 7440 from a public network. The static demo is the portable distribution for external viewers.

## Operating systems

The portal provisions three operating systems. The operator chooses one when creating an instance.

| System | Image on the host | First access |
| --- | --- | --- |
| Ubuntu Server 24.04 LTS | Signed Canonical cloud image | `ssh -J <host> ubuntu@<ip>` |
| Kali Linux 2026.3 | Official cloud-init image, checked against the published `SHA256SUMS`, converted once to qcow2 as `kali-2026.3.qcow2` | `ssh -J <host> kali@<ip>` |
| Windows Server 2025 (evaluation) | Microsoft evaluation ISO placed in the base image directory as `windows-server-2025-eval.iso` | Browser console as `Administrator`, then RDP or OpenSSH |
| Windows 10 22H2 | Your own ISO, installed as `windows-10.iso`. The portal installs the Pro edition | Browser console as `admin`, then RDP or OpenSSH |
| Windows 11 25H2 | Your own ISO, installed as `windows-11.iso`. The portal installs the Pro edition | Browser console as `admin`, then RDP or OpenSSH |

Put each base image in `/var/lib/libvirt/images/shark-cloud-base` with mode `0444`. A guest whose image is missing fails with a clear message and creates no domain.

Linux guests use cloud-init and a copy-on-write volume, so creation takes seconds. Kali needs at least 2 vCPU, 2 GiB RAM and 30 GiB disk because its image has a 25 GiB volume.

Windows installs unattended from the ISO. An answer file on a small seed ISO partitions the disk, applies the image, sets the Administrator password shown once at creation, enables Remote Desktop and OpenSSH with the operator key, then deletes the answer file from the guest. Setup runs on SATA storage and an e1000e network card, so it needs no extra drivers, and takes about 20 minutes. The instance gets a private address only when setup finishes. Windows 10 and 11 install the Pro edition with a local `admin` account, so the guests are not activated and show an activation notice. Windows 11 starts with UEFI, Secure Boot and a virtual TPM provided by swtpm, and the portal presses a key for the boot-from-DVD prompt. The size is raised to at least 2 vCPU, 4 GiB RAM and 60 to 64 GiB disk. The Server evaluation licence lasts 180 days. No Windows guest is activated, and the operator is responsible for licensing.

The project ceiling is 10 instances, 16 vCPUs and 24 GiB of allocated memory, with a 2 GiB reserve kept free on the host.

## One-click applications

The Apps page lists three applications: GLPI, a web server and a Docker host. Choosing one creates an Ubuntu instance on the NAT network, waits for SSH, then runs a bundled playbook from `blueprints/` on the host. The instance shows Configuring until the playbook ends. A second worker runs these jobs, so a long installation does not block other operations. When it fails, the Operations page shows the last lines of the Ansible output, and the instance stays available for inspection or deletion.

Applications need the NAT network and Ubuntu, because the playbooks download packages. The control plane uses its own SSH key, created in `/var/lib/shark-cloud/deploy` and readable only by the service account. Its public half is added to the guests created with an application, next to the operator key. That key can run commands as root on those guests, the same trust the service already has over libvirt. Delete the key pair to stop deploying applications, and recreate it with `ssh-keygen -t ed25519 -N ` as the service user.

Each playbook generates its own passwords on the guest, in files readable only by root, and never prints them. For GLPI, read the administrator password with `sudo cat /root/.glpi-admin-password` over SSH. The demo accounts are disabled and the web installer is removed. GLPI listens on HTTP inside the private network, so reach it with an SSH tunnel such as `ssh -L 8081:<ip>:80 shark`.

To add an application, drop a playbook in `blueprints/`, add an entry to `BLUEPRINTS` in `server.py` with a name, port and minimum size, and redeploy.

## Lab networks

A lab network is a libvirt network without forwarding. Its guests get addresses from a private DHCP range under `10.77.<n>.0/24` and reach only each other and the host gateway. They have no Internet access, cannot reach the NAT network or its guests, and cannot open the host services: libvirt filters inbound traffic from the bridge, so the host answers DNS only. The portal allows four lab networks. It starts a network on demand when a guest on it starts, and does not restart networks after a host reboot by itself.

Create a network on the Lab networks page, then choose it in the Network field when creating an instance. Reach lab guests from the TUF with `ssh -J shark <user>@10.77.<n>.<host>` or through the portal consoles. Linux guests configured with cloud-init still receive the operator key, so no Internet access is needed. Delete a lab network only after deleting its instances. Use snapshots to return a target to a clean state between exercises. Do not give a guest a second connection to the NAT network if the exercise must stay isolated.

## Backups

Choose Backups next to a running or stopped guest to create, restore or delete a backup. A backup is a full, standalone qcow2 copy of the system disk, with no link to the base image. For a running guest libvirt copies the disk while it runs, with no shutdown and no guest agent, so the result is crash-consistent: it is what the disk would hold after a power cut. A stopped guest is copied with `qemu-img convert`.

Restoring needs the guest stopped. It rebuilds the disk from the backup, then clears the snapshot records that pointed inside the old disk. Each instance keeps at most three backups, stored in `/var/lib/libvirt/images/shark-cloud/backups/<instance id>/` with mode 0600. The control plane creates each target file itself before the live backup, so the file stays readable by the service afterwards. Backups are deleted with the instance. They live on the same disk as the guests, so they protect against deletion and corruption of a guest, not against losing the host. UEFI variables of Windows 11 guests are not part of a backup.

## Scenarios

The Scenarios page deploys several instances together. A background worker runs the steps in order and reports progress on the page. It reuses the console's own create, stop, start and delete operations, so quotas, the host memory check and the Operations history apply. Before it starts, the portal checks that the whole scenario fits the quota and the host memory, so a scenario never starts half-built because of capacity.

**Cybersecurity lab.** Creates a lab network with NAT, deploys the vulnerable web lab (DVWA on port 8080 and OWASP Juice Shop on port 3000) and a Kali attacker, then stops both guests, redefines the network without forwarding and starts them again. The network keeps Internet access only while the target installs. Afterwards it is isolated, as in the Lab networks section.

**Active Directory enterprise.** Installs a Windows Server 2025 guest and waits for SSH. It then promotes the server to the domain controller of `lab.local` with PowerShell over SSH, using the deployment key, and waits for the domain services after the reboot. It creates the organisational units Employees, Helpdesk, Servers and Workstations, a Helpdesk group and three sample users with random passwords written to `C:\lab\users.csv`, readable only by Administrators. Only then does it create a Windows 10 and a Windows 11 workstation. Each workstation points its DNS at the controller and joins the domain on first logon, retrying for twenty minutes. The worker finishes when both computers appear in Active Directory. The domain administrator password is the Administrator password of the controller. It is shown once, from the Credentials button.

Passwords created with a scenario's instances are held in memory only and returned once by the Credentials button. A service restart loses them. Deleting a scenario deletes its instances and its network. A scenario interrupted by a restart is marked failed and can be deleted.

## Security events

The Operations page lists the latest sign-ins, failed attempts, lockouts and sign-outs of the console, from the `audit` table, which keeps 500 events. Operations on instances are in the operation history above it. When the console runs behind the gateway, the client address shown is the gateway's loopback address.

## Home-lab monitoring and alerts

The gateway monitors the host and the services around the virtual machines, so one console and one login cover everything. It samples CPU, memory, temperature, network and load every 15 seconds and keeps one hour. Every few seconds it also probes the services listed in `/etc/shark-cloud/homelab.json`, reads the container list from a Docker API proxy, reports disk usage and the age of the last laptop backup, and turns the results into a list of checks. The Services page shows them and lets you read a container's logs or restart it. Containers whose name starts with `shark` and the proxy itself cannot be restarted from the console.

**Settings.** Copy `deploy/homelab.example.json` to `/etc/shark-cloud/homelab.json` and list your own services (`check` is the URL probed, `link` the address opened from the console) and disks (a path, shown only when it is a mount point). `docker_url` defaults to `http://127.0.0.1:2375`. `backups_dir` is optional: a folder that holds one dated folder per backup (`2026-11-19`), plus `in-progress` while one runs. The gateway runs sandboxed without access to home directories, so point `backups_dir` at a folder it can read.

**Docker proxy.** `deploy/docker-proxy/compose.yml` runs the Tecnativa Docker socket proxy on `127.0.0.1:2375`. It answers container listing, logs and restarts, and refuses images, volumes, networks and exec sessions. The image only honours restarts when write methods are on, so it also accepts container creation. Only processes on the host can reach it, and the service account that uses it is as privileged as the one that controls libvirt.

**Secrets.** Three optional secrets live in files readable only by the service account, and the gateway never logs them: `ntfy-topic` for push alerts, `netbird-token` for the VPN peer list and `healthcheck-url` for the dead man's switch. Store one with `sudo bash deploy/set-secret.sh ntfy-topic`, which reads it without echo. A missing file simply leaves the feature off, and the Alerts panel shows only the first three characters of the topic.

**Alerts.** A problem that lasts two checks in a row (about a minute) sends one notification through ntfy, and another when it clears. Install the ntfy app, subscribe to the topic and use Send a test notification on the Services page. For a "server offline" alert, create a one-minute check on Healthchecks.io, add the ntfy integration to it and store its ping URL as `healthcheck-url`: the gateway pings it every minute, so silence means the host, Docker or Shark is down.

**Install on a phone.** With the VPN on, open the console in the phone browser and use Share, Add to Home Screen. The web app manifest and icons are served by the gateway. Offline mode needs HTTPS, so it works only on `localhost` for now.

## Remote desktop of the host

The Desktop page opens the graphical session of the server itself in the browser, using the same noVNC client as the virtual machine consoles. The gateway bridges the WebSocket to a VNC server that listens on `127.0.0.1:5900` only, so nothing else on the network can reach it. Opening the desktop needs the console session, the same page origin and a free slot: one desktop window at a time, for at most 30 minutes, and it closes when the session ends.

Setup on the desktop machine, as the desktop user and not as root: install `tigervnc-scraping-server` (it provides `x0vncserver`, which shares an existing X11 session), then run `bash deploy/setup-desktop.sh`. The script creates a random eight-character VNC password in `~/.vnc/shark-passwd`, adds a login autostart entry that starts the server on loopback, and stores the same password in `/etc/shark-cloud/desktop-password`, readable only by the service account. The console fetches that password after the session check and gives it to noVNC, so you never type it. Set `SHARK_DESKTOP_VNC` and `SHARK_DESKTOP_PASSWORD_FILE` in `/etc/shark-cloud/gateway` to use other values. The gateway refuses a VNC address that is not loopback.

Anything done in the desktop happens on the real machine, and a locked screen needs the user password. Shark's game streaming keeps working: both tools read the same screen.

## Snapshots and load graphs

Choose Snapshots next to a running or stopped guest to create, restore or delete a snapshot. Libvirt stores it inside the guest disk. A snapshot of a running guest includes its memory, so restoring it returns to the exact running state. Each instance keeps at most five snapshots. Deleting an instance also deletes its snapshots. Windows 11 guests have a virtual TPM and UEFI firmware, so libvirt may refuse a snapshot for them. Snapshots share the disk with the guest: they are not backups, and they do not protect against losing the host.

The control plane samples CPU and memory of every running guest every five seconds and keeps one minute of history in memory. The Load column shows CPU as a graph scaled to the busiest sample, with the latest CPU percentage and memory in use. The history resets when the service restarts.

## Service and data

| Location | Purpose |
| --- | --- |
| `/opt/shark-cloud` | Installed application and static demo |
| `/etc/shark-cloud/config` | Service settings and operator key hash |
| `/etc/shark-cloud/gateway` | Private gateway and monitoring upstream settings |
| `/var/lib/shark-cloud/control.sqlite3` | Inventory and operation records |
| `/var/lib/libvirt/images/shark-cloud` | Managed instance volumes |
| `/var/lib/libvirt/images/shark-cloud-base` | Verified, read-only backing images |

Use `systemctl status shark-cloud` and `journalctl -u shark-cloud` for service diagnostics. Review a failed operation before retrying. If creation failed partway, delete the failed instance in the console before recreating it. Rebuilds can restart the console independently of running guests.

The service runs as a dedicated account with access to the libvirt system connection. Libvirt access is privileged. The application restricts its own API to its recorded instances and invokes fixed command arguments. Do not use this deployment as a tenant security boundary.

For recovery, back up the database, configuration, libvirt domain definitions, backing images and guest volumes consistently. Use a coordinated shutdown or a hypervisor-supported backup workflow for writable images.
