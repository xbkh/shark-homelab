# Interview walkthrough and verification

## Two-minute walkthrough

1. Open the portfolio demo. Explain that the same frontend is deployed on a real KVM host, and the shareable demo simulates hypervisor operations.
2. Show available capacity and quotas. Create a Standard instance named `interview-web`.
3. Follow the operation and open the private address and SSH connection details. Explain the NAT network and jump host.
4. Open noVNC or Serial on a running guest. On the private console, `console-studio` demonstrates the graphical device and local login. The `portfolio-web` guest demonstrates the Ansible-configured workload over SSH.
5. Show the operation history and discuss one failure you fixed: QEMU needed directory traversal permission for the private volume directory, despite the controller being able to write there.

## Verified on the Sharkoon

- libvirt reported the existing OpenTofu proof-of-concept guest and the portal-managed guest separately.
- The console API rejected unauthenticated inventory access, invalid names and duplicate instance names.
- A disposable instance completed create, stop, start, restart and delete operations.
- `portfolio-web` received a managed private address, accepted SSH through the jump host, and reported `cloud-init status: done`.
- The Ansible play on that guest finished with zero failed or unreachable hosts. The health endpoint returned `{"service":"portfolio-web","status":"ok","configuredBy":"Ansible"}`.
- The static demo was opened in a browser and a simulated instance progressed from Provisioning to Running.

- The unified gateway returned real service status, backup state, VPN configuration, CPU history and a container log.
- A live guest authenticated over the serial WebSocket and executed a shell command.
- A live 1280×800 framebuffer was decoded over the VNC WebSocket. The session closed on logout, and anonymous and cross-origin upgrade requests were rejected.
- The browser demo displayed the noVNC dialog with an explicit simulation label. The production browser graphical session was validated at protocol level.

To repeat the live API smoke test, run `tests/live_smoke.py` on the host with the deployment URL and a readable operator key file. It creates a dedicated test VM and deletes it by default.
