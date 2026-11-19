# Roadmap

## Done

- Virtual machines on KVM: Ubuntu, Kali, Windows Server 2025, Windows 10 and Windows 11.
- One-click applications and multi-instance scenarios (Active Directory enterprise, cybersecurity lab).
- Isolated lab networks, snapshots, backups, load graphs and a security events log.
- Home-lab monitoring in the same console: host metrics, service checks, containers, disks, backups, VPN peers.
- Push alerts through ntfy and an external dead man's switch.
- Installable app (PWA) and browser consoles (noVNC, serial).

## Next

- **Remote desktop of the host** in the browser, next to the VM consoles.
- **HTTPS** behind a TLS proxy so the service worker and offline mode work everywhere.
- **Persistent history** of host metrics in SQLite, to keep weeks of graphs.
- **Off-host backups** of VM disks to a second disk or machine.
- **Multi-user accounts** with per-person quotas, if more than one operator ever needs access.

## Considered and rejected

- **Native iOS app**: building needs macOS and Xcode, and sideloaded apps expire every 7 days. The installable web app covers the need.
- **Custom VPN or cloud storage**: NetBird (WireGuard) and Nextcloud or Immich are mature and audited. Shark wraps them and does not replace them.
