#!/usr/bin/env bash
# Share the desktop of this machine with the Shark console. Run as the desktop user, not as root.
# It starts a VNC server that listens on loopback only, protected by a random password that only
# the gateway can read. Requires x0vncserver (package tigervnc-scraping-server) and an X11 session.
set -euo pipefail
if (( EUID == 0 )); then
    printf 'Run this as the desktop user, not as root.\n' >&2
    exit 2
fi
command -v x0vncserver >/dev/null || { printf 'Install tigervnc-scraping-server first.\n' >&2; exit 1; }
command -v vncpasswd >/dev/null || { printf 'vncpasswd is missing.\n' >&2; exit 1; }
password=$(python3 -c 'import secrets, string; print("".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(8)))')
mkdir -p "$HOME/.vnc" "$HOME/.config/autostart"
chmod 0700 "$HOME/.vnc"
printf '%s\n' "$password" | vncpasswd -f > "$HOME/.vnc/shark-passwd"
chmod 0600 "$HOME/.vnc/shark-passwd"
cat > "$HOME/.config/autostart/shark-desktop-vnc.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Shark desktop sharing
Comment=VNC server for the Shark console, loopback only
Exec=x0vncserver -display :0 -localhost yes -rfbport 5900 -SecurityTypes VncAuth -PasswordFile $HOME/.vnc/shark-passwd
X-GNOME-Autostart-enabled=true
DESKTOP
# The gateway reads the same password from a file only the service account can open.
printf '%s\n' "$password" | sudo install -o shark-cloud -g shark-cloud -m 0400 /dev/stdin /etc/shark-cloud/desktop-password
printf 'Desktop sharing is configured. Log out and in, or start it now with:\n  x0vncserver -display :0 -localhost yes -rfbport 5900 -SecurityTypes VncAuth -PasswordFile %s/.vnc/shark-passwd &\n' "$HOME"
