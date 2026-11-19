# Shark

A private cloud and home-lab platform in one console. It provisions Ubuntu, Kali Linux and Windows guests on KVM, configures them with Ansible, and groups them into ready-made scenarios such as an Active Directory enterprise or a cybersecurity range. The same console watches the host and its services, restarts containers, sends push alerts and installs on a phone as an app. One service, one login, one address.

The private deployment runs on a Sharkoon server (Ryzen 5 2400G, 32 GB RAM, one NVMe disk) reached over a VPN. A static portfolio demo uses simulated data, so it needs no credentials, hypervisor or network access to the lab.

## Video walkthrough

[![Shark v1.0.0 video walkthrough thumbnail](docs/screenshots/video-walkthrough.jpg)](https://youtu.be/lbfirAuc2FI)

[Watch the 41-second demo](https://youtu.be/lbfirAuc2FI) · [Try the interactive demo locally](#try-the-demo)

## What it does

| Area | Capability |
| --- | --- |
| Instances | Ubuntu Server 24.04, Kali Linux, Windows Server 2025, Windows 10 and Windows 11. Linux guests are ready in seconds from copy-on-write images and cloud-init. Windows installs unattended from your own ISO in about 20 minutes. |
| Applications | One click deploys GLPI (service desk), an Nginx web server, a Docker host or a deliberately vulnerable web lab. The portal creates the instance, waits for SSH and runs a bundled Ansible playbook. |
| Scenarios | One click deploys several instances together. **Active Directory enterprise**: a domain controller, sample OUs, users and a Helpdesk group, and two workstations that join the domain on first logon. **Cybersecurity lab**: a Kali attacker and a vulnerable target on a network that is cut off from the Internet once the target is ready. |
| Networks | Isolated lab networks with their own subnet and DHCP, no route to the Internet, the home network or other guests, and no access to host services except DNS. |
| Protection | Snapshots with memory state, and full standalone disk backups taken while a guest runs. Restore returns a guest to an earlier state. |
| Operations | Start, stop, restart and delete, with an operation history, project quotas and a capacity check before every creation. A one-minute CPU and memory graph for each running guest. |
| Consoles | noVNC and serial consoles in the browser. The graphics device uses a libvirt file descriptor, so it has no listening port. |
| Home lab | Host CPU, memory, temperature and network, service availability checks, Docker containers with logs and restart, disk usage, laptop backup status and VPN peers, built into the console. |
| Alerts | Push notifications through ntfy when a problem lasts two checks and when it clears, and an external dead man's switch that rings when the host or Shark goes silent. |
| Desktop | The graphical desktop of the server itself, in the browser through noVNC, next to the virtual machine consoles. |
| App | Installs on a phone from the browser, with a web app manifest and icons. |
| Monitoring | Network and application probes, response history, an incident timeline and on-demand diagnostics. |
| Maintenance | Storage capacity, NVMe SMART data, available packages, reboot status and update history. |

## Screenshots

| Scenarios | Lab networks |
| --- | --- |
| ![Scenarios page with the Active Directory and cybersecurity scenarios](docs/screenshots/scenarios.png) | ![Lab networks page](docs/screenshots/labs.png) |
| **Applications** | **Operations** |
| ![One-click applications](docs/screenshots/apps.png) | ![Operation history](docs/screenshots/operations.png) |
| **Home lab: services, containers and alerts** | **Remote desktop of the host** |
| ![Services page with availability checks, containers and alerts](docs/screenshots/services.png) | ![Desktop page](docs/screenshots/desktop.png) |

## Try the demo

Requires Python 3 and Bash.

```sh
bash demo/build.sh
python3 -m http.server 8080 --bind 127.0.0.1 --directory dist
```

Open <http://127.0.0.1:8080>. The demo runs the same frontend as the private console. Its data is simulated, actions change in-memory state only and reset on reload.

## Architecture

```mermaid
flowchart LR
  O[Operator browser] -->|VPN and operator key| GW[Workspace gateway]
  GW -->|loopback, route whitelist| API[Compute API]
  GW --> H[Home-lab module]
  H -->|HTTP checks| S[Home-lab services]
  H -->|loopback Docker proxy| D[Containers]
  H -->|push| N[ntfy and Healthchecks]
  GW --> M[Diagnostics and maintenance collectors]
  GW -->|authenticated WebSocket| L
  GW -->|WebSocket bridge, loopback VNC| X[Host desktop]
  API --> DB[(SQLite: inventory, jobs, scenarios)]
  API --> W1[Lifecycle worker]
  API --> W2[Configuration worker]
  API --> W3[Scenario worker]
  W1 --> L[libvirt / KVM]
  W2 -->|Ansible over SSH| G[Guests]
  W3 -->|same operations as the console| API
  W3 -->|PowerShell over SSH| G
  L --> G
  I[Signed cloud images and your ISOs] --> G
  C[cloud-init seed or Windows answer file] --> G
```

- The **gateway** is the only network entry point. It checks the operator session, forwards a fixed list of routes to the compute API on loopback and serves the home-lab views itself.
- The **home-lab module** runs inside the gateway: it samples the host, probes services, talks to a loopback-only Docker proxy and sends alerts. Its optional secrets sit in files readable only by the service account.
- The **compute API** is a single Python service with a SQLite database. It validates every request, enforces quotas and queues jobs.
- Three **workers** run in separate threads. Lifecycle jobs use libvirt. Configuration jobs run Ansible. The scenario worker deploys groups of instances by calling the same operations as the console, so quotas, capacity checks and history apply to scenarios too.
- Each Linux guest gets a **cloud-init** seed. Each Windows guest gets an **answer file** and a setup script on a small configuration disk.

More detail: [operations guide](docs/operations.md) and [verified results and interview walkthrough](docs/demo-script.md).

## Security model

- The service runs as a dedicated account with libvirt access, which is privileged. It is built for a private lab and is not a tenant boundary.
- The console binds to a VPN address or loopback and uses HTTP inside that encrypted tunnel. Do not expose it to the Internet.
- The browser session expires after eight hours. The operator key is stored hashed and is never logged.
- The host desktop is shared by a VNC server that listens on loopback only. Its random password is readable only by the service account and handed to the browser after the console session check, and one desktop window can be open at a time.
- Container restarts go through a Docker socket proxy that listens on loopback, refuses images, volumes, networks and exec sessions, and cannot be used by the console to restart Shark's own containers. The proxy image needs write calls enabled for restarts, so the service account is treated as privileged.
- The ntfy topic, the VPN token and the heartbeat URL are optional secrets stored in root-owned files that only the service can read.
- A separate deployment key lets the control plane configure guests it deploys applications and scenarios on. It is readable only by the service account.
- Generated passwords are shown once and stored only on the guest, in files readable by root or Administrators. Windows answer files are deleted from the guest after setup.
- Lab networks are libvirt networks without forwarding. The host filters inbound traffic from their bridges, so a guest on one can only reach DNS on the host.
- Windows media and the OpenSSH package are checked: the OpenSSH installer must carry a valid Microsoft signature before it is installed.

## Repository layout

| Path | Purpose |
| --- | --- |
| `server.py` | Compute API, jobs, quotas, networks, snapshots, backups, metrics |
| `compute.py` | libvirt, cloud-init and Windows answer-file generation |
| `scenarios.py` | Multi-instance scenarios and their orchestration |
| `gateway.py` | Workspace gateway: session check, route whitelist, console WebSockets, home-lab routes |
| `homelab.py` | Host metrics, service probes, containers, backups, VPN peers, alerts |
| `desktop.py` | WebSocket bridge to the loopback VNC server of the host desktop |
| `static/` | Operator console (plain JavaScript, no build step) |
| `demo/` | Static portfolio demo with simulated data |
| `blueprints/` | Ansible playbooks behind the one-click applications |
| `deploy/` | Installer, systemd units, Docker proxy compose file, collectors and secret helper |
| `tests/` | Unit tests and a live smoke test |

## Development

```sh
python3 -m unittest discover -s tests -p "test_*.py" -v
```

The unit tests need no hypervisor: they replace libvirt with an in-memory stand-in and cover quotas, size floors, validation, network and scenario guards, the Windows answer file, the gateway route whitelist and the home-lab module against small local servers. `tests/live_smoke.py` runs the full instance lifecycle against a real deployment. Continuous integration also checks JavaScript syntax, the Ansible playbooks, shell scripts and the demo build.

## Scope and limits

One hypervisor, one operator and a private NAT network. The application enforces ten guests, sixteen virtual CPUs and twenty-four GiB of allocated memory, and keeps 2 GiB free on the host. Backups and snapshots stay on the host disk, so they protect against mistakes and not against losing the machine. Windows 11 guests use UEFI and a virtual TPM, which libvirt may refuse to snapshot. Multi-user accounts, high availability, identity federation and billing are out of scope.
