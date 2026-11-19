const dialog = document.getElementById("remote-console");
const screen = document.getElementById("remote-screen");
const status = document.getElementById("remote-status");
const help = document.getElementById("remote-help");
const keyboard = document.getElementById("remote-keyboard");
const enter = document.getElementById("remote-enter");
const reset = document.getElementById("remote-reset");
const full = document.getElementById("remote-full");
let dispose = () => {};
let generation = 0;
let sendEnter = () => {};
let sendReset = () => {};
let focusKeyboard = () => {};

function load(location, kind) {
  const existing = document.querySelector(`[data-library="${location}"]`);
  if (existing) return existing.loaded;
  const tag = document.createElement(kind === "style" ? "link" : "script");
  tag.dataset.library = location;
  if (kind === "style") {
    tag.rel = "stylesheet";
    tag.href = location;
  } else {
    tag.src = location;
  }
  tag.loaded = new Promise((resolve, reject) => {
    tag.onload = resolve;
    tag.onerror = () => {
      tag.remove();
      reject(new Error("Console assets could not be loaded."));
    };
  });
  document.head.append(tag);
  return tag.loaded;
}

function webSocketUrl(vm, mode) {
  const url = new URL(vm.id === "desktop" ? "/ws/desktop" : `/ws/${encodeURIComponent(vm.id)}/${mode}`, location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  return url.href;
}

function simulated(vm, mode) {
  const pane = document.createElement("div");
  pane.className = "sim-screen";
  const heading = document.createElement("strong");
  heading.textContent = vm.id === "desktop" ? "Host desktop · noVNC" : mode === "graphics" ? "Graphical console · noVNC" : "Serial console · ttyS0";
  const boot = document.createElement("span");
  boot.textContent = vm.id === "desktop" ? "KDE Plasma · simulated desktop" : `Ubuntu 24.04 LTS · ${vm.name}`;
  const prompt = document.createElement("span");
  prompt.textContent = vm.id === "desktop" ? "The real desktop of the server opens here on the private workspace." : `${vm.name} login:`;
  pane.append(heading, boot, prompt);
  screen.append(pane);
  status.textContent = "Simulated session";
  help.textContent = vm.id === "desktop" ? "The private workspace opens the real desktop of the server. This preview has no connection to it." :
    "The private workspace connects directly to the hypervisor. This preview has no connection to a guest.";
}

async function graphics(vm, current) {
  const {default: RFB} = await import("/vendor/novnc/core/rfb.js");
  if (generation !== current) return;
  const options = {wsProtocols: ["binary"]};
  if (vm.id === "desktop") {
    // The VNC password stays on the server. The console session unlocks it for this window only.
    const reply = await fetch("/api/desktop/credentials", {cache: "no-store"});
    if (!reply.ok) throw new Error("The desktop password is not configured on the server.");
    options.credentials = {password: (await reply.json()).password};
  }
  const rfb = new RFB(screen, webSocketUrl(vm, "graphics"), options);
  rfb.scaleViewport = true;
  rfb.background = "#08090c";
  rfb.addEventListener("connect", () => {
    status.textContent = "Connected through noVNC";
    reset.hidden = false;
  });
  rfb.addEventListener("disconnect", () => {
    status.textContent = vm.id === "desktop" ? "Disconnected. The desktop sharing service may be stopped." : "Disconnected. The instance may need to be started or its console enabled.";
    reset.hidden = true;
  });
  sendReset = () => rfb.sendCtrlAltDel();
  dispose = () => rfb.disconnect();
}

async function serial(vm, current) {
  await Promise.all([
    load("/vendor/xterm/xterm.js", "script"), load("/vendor/xterm/xterm.css", "style"),
  ]);
  await load("/vendor/xterm/addons/fit/xterm-addon-fit.js", "script");
  if (generation !== current) return;
  const terminal = new window.Terminal({fontSize: 14, cursorBlink: true,
    theme: {background: "#08090c", foreground: "#eef0f6"}});
  const fit = new window.FitAddon.FitAddon();
  terminal.loadAddon(fit);
  terminal.open(screen);
  fit.fit();
  const observer = new ResizeObserver(() => fit.fit());
  observer.observe(screen);
  const socket = new WebSocket(webSocketUrl(vm, "serial"), ["binary"]);
  const encoder = new TextEncoder();
  const send = (text) => {
    if (socket.readyState === WebSocket.OPEN) socket.send(encoder.encode(text));
  };
  socket.binaryType = "arraybuffer";
  socket.onmessage = (event) => terminal.write(new Uint8Array(event.data));
  socket.onopen = () => {
    status.textContent = "Connected to guest serial port";
    keyboard.hidden = enter.hidden = false;
    terminal.focus();
    send("\r");
  };
  socket.onclose = () => {
    status.textContent = "Disconnected. Reopen the console to reconnect.";
    keyboard.hidden = enter.hidden = true;
  };
  terminal.onData(send);
  sendEnter = () => send("\r");
  focusKeyboard = () => terminal.focus();
  dispose = () => {
    observer.disconnect();
    socket.close();
    terminal.dispose();
  };
}

document.addEventListener("shark-console", async (event) => {
  const {vm, mode} = event.detail;
  if (dialog.open) return;
  const current = ++generation;
  document.getElementById("remote-title").textContent = `${vm.name} / ${mode === "graphics" ? "noVNC" : "Serial console"}`;
  status.textContent = "Connecting…";
  help.textContent = vm.id === "desktop" ? "This is the desktop of the Sharkoon itself. Anything you do here happens on the real server." :
    "Use the guest’s local account at the login prompt. SSH key access remains available separately.";
  keyboard.hidden = enter.hidden = reset.hidden = true;
  full.hidden = !screen.requestFullscreen;
  dialog.showModal();
  try {
    if (window.sharkDemoRequest) simulated(vm, mode);
    else if (mode === "graphics") await graphics(vm, current);
    else await serial(vm, current);
  } catch (error) {
    if (generation === current) status.textContent = error.message;
  }
});

document.getElementById("remote-close").onclick = () => dialog.close();
keyboard.onclick = () => focusKeyboard();
enter.onclick = () => sendEnter();
reset.onclick = () => sendReset();
full.onclick = () => screen.requestFullscreen().catch(() => { status.textContent = "Fullscreen is unavailable."; });
dialog.addEventListener("close", () => {
  generation += 1;
  dispose();
  dispose = () => {};
  screen.replaceChildren();
});
