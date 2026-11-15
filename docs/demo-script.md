# Interview walkthrough and verification

## Two-minute walkthrough

See the recorded [Shark Cloud video walkthrough](https://youtu.be/lbfirAuc2FI) for a short introduction.

Start with the static portfolio demo. It uses the same frontend as the private Sharkoon console and shows simulated data.

| Time | Show | Explain |
| --- | --- | --- |
| 0:00–0:25 | **Instances**, then **noVNC** on a running demo guest | The live console manages KVM/libvirt guests over the private network. The browser console is simulated in this demo. |
| 0:25–0:55 | **Monitoring → Status & incidents** | Open the resolved Nextcloud incident. Read the failed check, start time, recovery time and duration. Show the other service checks and run diagnostics. |
| 0:55–1:20 | **Maintenance → System health** | Read the disk health and restart requirement. Expand the package history to show how an operator can tell what changed. |
| 1:20–2:00 | Versioned preview from Git | Show the commit in `release.json`. Explain the recorded rehearsal: a candidate with a JavaScript syntax error was rejected, and activating the previous commit restored the older demo. |

For the last step, prepare two local previews as documented in the [operations guide](operations.md#versioned-portfolio-previews). Keep the running lab outside the rehearsal. Use the static demo when sharing the project with someone outside your VPN.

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
