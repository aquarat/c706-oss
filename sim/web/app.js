// SPDX-License-Identifier: GPL-3.0-or-later
// C706 simulator page: draws screen rectangles from the WebSocket, sends keys,
// touch and tape controls. Protocol: sim/server.py.
"use strict";

const canvas = document.getElementById("screen");
const ctx = canvas.getContext("2d");
const $ = (id) => document.getElementById(id);
let ws = null;
let scale = 1;
let lastStatus = null;
let seeking = false;
let backlight = 1023;

// RGB565 -> RGBA (as little-endian uint32: 0xAABBGGRR)
const LUT = new Uint32Array(65536);
for (let p = 0; p < 65536; p++) {
  const r = (p >> 11) & 31, g = (p >> 5) & 63, b = p & 31;
  LUT[p] = 0xff000000 | (((b << 3) | (b >> 2)) << 16) | (((g << 2) | (g >> 4)) << 8) | ((r << 3) | (r >> 2));
}

function send(msg) {
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(msg));
}

async function inflate(bytes) {
  const s = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(s).arrayBuffer());
}

let chain = Promise.resolve();
function onRect(buf) {
  const dv = new DataView(buf);
  const flags = dv.getUint8(1);
  const x = dv.getUint16(2, true), y = dv.getUint16(4, true);
  const w = dv.getUint16(6, true), h = dv.getUint16(8, true);
  const body = new Uint8Array(buf, 10);
  chain = chain.then(async () => {
    const raw = (flags & 1) ? await inflate(body) : body;
    const px = new Uint16Array(raw.buffer, raw.byteOffset, w * h);
    const img = ctx.createImageData(w, h);
    const out = new Uint32Array(img.data.buffer);
    for (let i = 0; i < out.length; i++) out[i] = LUT[px[i]];
    ctx.putImageData(img, x, y);
  }).catch((e) => console.error(e));
}

function fmtTime(s) {
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(sec).padStart(2, "0");
}

function onStatus(st) {
  lastStatus = st;
  const tp = st.tape;
  $("play").textContent = tp.playing && !tp.ended ? "Pause" : "Play";
  $("tapetime").textContent = fmtTime(tp.pos) + " / " + fmtTime(tp.duration);
  $("tapename").textContent = tp.name + (tp.ended ? " (ended)" : "");
  const seek = $("seek");
  seek.max = Math.max(1, Math.floor(tp.duration));
  if (!seeking) seek.value = Math.floor(tp.pos);
  const sp = $("speed");
  if (document.activeElement !== sp) sp.value = String(st.speed);
  backlight = st.panel.backlight;
  canvas.style.filter = st.panel.on ? "brightness(" + Math.max(0.04, backlight / 1023).toFixed(3) + ")" : "brightness(0)";
  const n = st.nrf;
  $("batt").textContent = n.battery_pct.toFixed(1) + " % " + n.battery_mv + " mV";
  if (document.activeElement !== $("battery")) $("battery").value = Math.round(n.battery_pct);
  for (let k = 0; k < 5; k++) {
    $("key" + k).classList.toggle("down", n.keys_down.includes(k));
  }
  if (st.ble) renderBle(st.ble.peripherals || []);
  $("axsbox").classList.toggle("off", !st.axs);
  $("axsnote").textContent = st.axs ? "" : "no AXS groupset in this world (--no-axs, or the tape has no speed)";
  const bleText = st.ble ? (st.ble.peripherals.map((p) => p.kind + ":" + (p.dropped ? "away" : p.connected ? "linked" : "adv")).join(" ") || "none") +
    ", links " + st.ble.links + (st.ble.scanning ? ", scanning" : "") : "-";
  const chans = Object.entries(n.channels).map(([t, c]) => t + ":" + c.state + "(" + c.pages + ")").join(" ") || "none";
  const g = st.gnss;
  const sel = $("gnsscond");
  if (document.activeElement !== sel) sel.value = g.condition === "urban" || g.condition === "tunnel" ? g.condition : "clear";
  const sky = g.sky || {};
  const dop = (v) => (v == null ? "--" : Number(v).toFixed(1));
  $("gnsssky").textContent = sky.sats_view == null ? "" :
    (sky.fix ? "fix" : "no fix") + ", " + sky.sats_used + "/" + sky.sats_view + " sats, HDOP " + dop(sky.hdop) + " PDOP " + dop(sky.pdop);
  const utc = new Date(st.utc * 1000).toISOString().replace("T", " ").slice(0, 19);
  $("status").textContent =
    "app      " + (st.app.name || "-") + (st.app.running ? " running" : " stopped") + ", boots " + st.app.boots +
      (st.app.real_gfx ? "" : "  (host gfx library not built: stand-in surface)") + "\n" +
    "time     " + st.t.toFixed(1) + " s virtual, " + utc + " UTC, x" + st.speed + "\n" +
    "esp      " + (n.esp_on ? "on" : "OFF") + ", panel " + (st.panel.on ? "on" : "off") +
      ", backlight " + backlight + ", flushes " + st.panel.flushes + " (dropped " + st.panel.dropped + ")\n" +
    "nrf      frames tx " + n.counts.tx + " rx " + n.counts.rx + ", keys " + n.counts.keys + "\n" +
    "ant      " + chans + (n.ant_silent ? "  ANT SILENT (hardware reset clears)" : "") +
      ", kills " + n.kills + (n.scanning ? ", scanning" : "") + "\n" +
    "ble      " + bleText + "\n" +
    "gnss     " + g.state + (g.fix ? ", fix" : ", no fix") + ", " + g.baud + " baud, sentences " +
      g.counts.sentences + ", $PAIR rx " + g.counts.pair_rx + "\n" +
    "uart     overruns nrf " + st.uart.nrf_overruns + " gnss " + st.uart.gnss_overruns +
      ", garbled " + st.uart.gnss_garbled;
  const err = $("error");
  if (st.app.error) { err.textContent = st.app.error; err.classList.remove("hidden"); }
  else err.classList.add("hidden");
}

// one "present" checkbox per emulated BLE sensor; rebuilt when the set changes
const BLE_LABELS = { hr: "HR", power: "Power", csc: "Speed/cadence" };
let bleKey = null;
function renderBle(peris) {
  const box = $("blesensors");
  const key = peris.map((p) => p.kind + "/" + p.addr).join(",");
  if (key !== bleKey) {
    bleKey = key;
    box.textContent = "";
    if (!peris.length) {
      const s = document.createElement("span");
      s.className = "muted";
      s.textContent = "none in this world (--ble-sensors)";
      box.appendChild(s);
    }
    for (const p of peris) {
      const lab = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.dataset.ble = p.kind;
      cb.onchange = () => send({ t: "bledrop", kind: p.kind, on: !cb.checked });
      const st = document.createElement("span");
      st.className = "ble-state muted";
      st.dataset.bleState = p.kind;
      lab.append(cb, " " + (BLE_LABELS[p.kind] || p.kind) + " ", st);
      lab.title = p.name + " " + p.addr;
      box.appendChild(lab);
    }
  }
  for (const p of peris) {
    const cb = box.querySelector('input[data-ble="' + p.kind + '"]');
    if (cb && document.activeElement !== cb) cb.checked = !p.dropped;
    const st = box.querySelector('[data-ble-state="' + p.kind + '"]');
    if (st) st.textContent = p.dropped ? "(away)" : p.connected ? "(linked)" : "(advertising)";
  }
}

// AXS remote: Function 1..3 x single / double / long
function remote(fs, kind) {
  send({ t: "remote", fs, kind });
  const b = document.querySelector('.remote button[data-fs="' + fs + '"][data-kind="' + kind + '"]');
  if (b) { b.classList.add("flash"); setTimeout(() => b.classList.remove("flash"), 200); }
}
document.querySelectorAll(".remote button").forEach((b) => {
  b.onclick = () => remote(Number(b.dataset.fs), b.dataset.kind);
});
const REMOTE_KEYS = { BracketLeft: 1, BracketRight: 2, Backslash: 3 };

// emulated iPhone (sim/phone_emu.py): what the rider does on the phone
document.querySelectorAll("button[data-phone]").forEach((b) => {
  b.onclick = () => send({ t: "phone", cmd: b.dataset.phone });
});

function onLog(lines) {
  const el = $("log");
  const atEnd = el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
  el.textContent = (el.textContent + lines.join("\n") + "\n").split("\n").slice(-300).join("\n");
  if (atEnd) el.scrollTop = el.scrollHeight;
}

function connect() {
  ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { $("conn").textContent = "connected"; send({ t: "full" }); };
  ws.onclose = () => { $("conn").textContent = "disconnected, retrying"; setTimeout(connect, 1000); };
  ws.onmessage = (ev) => {
    if (typeof ev.data === "string") {
      const m = JSON.parse(ev.data);
      if (m.t === "status") onStatus(m);
      else if (m.t === "log") onLog(m.lines);
    } else if (new Uint8Array(ev.data, 0, 1)[0] === 1) {
      onRect(ev.data);
    }
  };
}

// ---- keys ------------------------------------------------------------------
const held = new Set();
function keyDown(k) { if (!held.has(k)) { held.add(k); send({ t: "key", k, down: true }); $("key" + k).classList.add("held"); } }
function keyUp(k) { if (held.has(k)) { held.delete(k); send({ t: "key", k, down: false }); $("key" + k).classList.remove("held"); } }

document.querySelectorAll(".key").forEach((b) => {
  const k = Number(b.dataset.k);
  b.addEventListener("pointerdown", (e) => { e.preventDefault(); b.setPointerCapture(e.pointerId); keyDown(k); });
  b.addEventListener("pointerup", () => keyUp(k));
  b.addEventListener("pointercancel", () => keyUp(k));
});

const KEYMAP = {
  a: 0, "1": 0, Escape: 0,
  b: 1, "2": 1,
  c: 2, "3": 2, " ": 2, Enter: 2,
  d: 3, "4": 3, ArrowRight: 3, ArrowDown: 3,
  e: 4, "5": 4, ArrowLeft: 4, ArrowUp: 4,
};
function keyOf(e) { return KEYMAP[e.key.length === 1 ? e.key.toLowerCase() : e.key]; }
window.addEventListener("keydown", (e) => {
  if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
  if (e.key === "p" && !e.repeat) { togglePlay(); return; }
  if (REMOTE_KEYS[e.code] !== undefined) {
    e.preventDefault();
    if (!e.repeat) remote(REMOTE_KEYS[e.code], e.shiftKey ? "long" : e.altKey ? "double" : "single");
    return;
  }
  const k = keyOf(e);
  if (k === undefined) return;
  e.preventDefault();
  if (!e.repeat) keyDown(k);
});
window.addEventListener("keyup", (e) => { const k = keyOf(e); if (k !== undefined) keyUp(k); });
window.addEventListener("blur", () => { for (const k of [...held]) keyUp(k); });

// ---- touch -----------------------------------------------------------------
let touching = false;
function pos(e) {
  const r = canvas.getBoundingClientRect();
  return { x: Math.round((e.clientX - r.left) * 320 / r.width), y: Math.round((e.clientY - r.top) * 480 / r.height) };
}
canvas.addEventListener("pointerdown", (e) => { canvas.setPointerCapture(e.pointerId); touching = true; send({ t: "touch", down: true, ...pos(e) }); });
canvas.addEventListener("pointermove", (e) => { if (touching) send({ t: "touch", down: true, ...pos(e) }); });
canvas.addEventListener("pointerup", () => { touching = false; send({ t: "touch", down: false }); });
canvas.addEventListener("pointercancel", () => { touching = false; send({ t: "touch", down: false }); });

// ---- controls --------------------------------------------------------------
function togglePlay() {
  if (!lastStatus) return;
  const tp = lastStatus.tape;
  send({ t: tp.playing && !tp.ended ? "pause" : "play" });
}
$("play").onclick = togglePlay;
$("speed").onchange = (e) => send({ t: "speed", v: Number(e.target.value) });
$("seek").addEventListener("input", () => { seeking = true; });
$("seek").addEventListener("change", (e) => { seeking = false; send({ t: "seek", pos: Number(e.target.value) }); });
document.querySelectorAll("[data-drop]").forEach((cb) => {
  cb.onchange = () => send({ t: "drop", sensor: cb.dataset.drop, on: !cb.checked });
});
$("gnss").onchange = (e) => send({ t: "gnss_loss", on: !e.target.checked });
$("gnsscond").onchange = (e) => send({ t: "gnss_condition", kind: e.target.value });
$("gnsscold").onclick = () => send({ t: "gnss_condition", kind: "cold" });
$("battery").onchange = (e) => send({ t: "battery", pct: Number(e.target.value) });
$("shot").onclick = () => {
  const a = document.createElement("a");
  a.href = "/screenshot.png?t=" + Date.now();
  a.download = "c706-sim-" + new Date().toISOString().replace(/[:.]/g, "-") + ".png";
  a.click();
};
$("zoom").onclick = () => {
  scale = scale === 1 ? 2 : 1;
  $("device").className = "scale" + scale;
  $("zoom").textContent = scale === 1 ? "2x" : "1x";
};
$("restart").onclick = () => send({ t: "reset" });
$("hwreset").onclick = () => send({ t: "hwreset" });
$("poweroff").onclick = () => send({ t: "poweroff" });
$("poweron").onclick = () => send({ t: "poweron" });

connect();
