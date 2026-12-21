# =============================================================================
# AirBeats — the phone view page (served by gui/phone_server.py)
#
# One self-contained HTML page: no files, no CDN, so it works inside the exe
# and on a Wi-Fi with no internet. Live data comes from /api/stream (SSE);
# buttons POST to /api/cmd. "Add to Home Screen" opens it full screen.
# =============================================================================

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#4f8cff"/><stop offset="1" stop-color="#8b5cf6"/></linearGradient></defs>
<rect width="96" height="96" rx="22" fill="url(#g)"/>
<path d="M18 56c6 0 6-16 12-16s6 24 12 24 6-36 12-36 6 28 12 28 6-8 12-8" fill="none"
 stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/></svg>"""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no">
<meta name="theme-color" content="#0f1117" media="(prefers-color-scheme: dark)">
<meta name="theme-color" content="#f4f5f8" media="(prefers-color-scheme: light)">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="AirBeats">
<link rel="manifest" href="/manifest.json">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<title>AirBeats</title>
<style>
:root {
  --bg: #0f1117; --card: #181b23; --card2: #20242e; --line: #2a2f3b;
  --fg: #eef0f5; --muted: #8b92a3; --accent: #4f8cff; --accent2: #8b5cf6;
  --green: #2ecc71; --yellow: #f1c40f; --red: #ff5a5f; --grey: #6b7280;
  --radius: 18px;
  --safe-t: env(safe-area-inset-top, 0px); --safe-b: env(safe-area-inset-bottom, 0px);
}
@media (prefers-color-scheme: light) {
  :root { --bg: #f4f5f8; --card: #ffffff; --card2: #eef0f5; --line: #e1e4ea;
          --fg: #151821; --muted: #6b7280; }
}
* { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--fg);
  font: 16px/1.35 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", sans-serif;
  -webkit-font-smoothing: antialiased; overscroll-behavior: none; }
body { display: flex; flex-direction: column; user-select: none; -webkit-user-select: none; }
button, select, input { font: inherit; color: inherit; }

/* ---- top bar ---- */
.top { position: sticky; top: 0; z-index: 5; padding: calc(var(--safe-t) + 10px) 18px 10px;
  display: flex; align-items: center; gap: 12px;
  background: color-mix(in srgb, var(--bg) 85%, transparent);
  backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px); }
.logo { width: 34px; height: 34px; border-radius: 10px; flex: none; }
.ttl { flex: 1; min-width: 0; }
.ttl h1 { margin: 0; font-size: 20px; font-weight: 700; letter-spacing: -.2px; }
.ttl p { margin: 0; font-size: 12.5px; color: var(--muted); white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; }
.pill { display: inline-flex; align-items: center; gap: 6px; padding: 6px 11px; border-radius: 99px;
  background: var(--card2); font-size: 13px; font-weight: 600; white-space: nowrap; }
.pill i { width: 8px; height: 8px; border-radius: 50%; background: var(--grey); }
.pill.live i { background: var(--green); box-shadow: 0 0 0 4px color-mix(in srgb, var(--green) 25%, transparent); }
.pill.wait i { background: var(--yellow); animation: blink 1s infinite; }
.pill.bad i { background: var(--red); }
@keyframes blink { 50% { opacity: .3; } }

/* ---- pages ---- */
main { flex: 1; overflow-y: auto; -webkit-overflow-scrolling: touch;
  padding: 4px 14px calc(var(--safe-b) + 86px); }
section { display: none; flex-direction: column; gap: 12px; animation: fade .18s ease; }
section.on { display: flex; }
@keyframes fade { from { opacity: 0; transform: translateY(4px); } }
.card { background: var(--card); border-radius: var(--radius); padding: 16px; }
.card h2 { margin: 0 0 12px; font-size: 13px; font-weight: 600; color: var(--muted);
  text-transform: uppercase; letter-spacing: .6px; }
.dim { opacity: .45; transition: opacity .3s; }

/* now playing */
.now { display: flex; align-items: flex-end; justify-content: space-between; gap: 10px; }
.now .big { font-size: 40px; font-weight: 800; letter-spacing: -1px; min-height: 48px;
  background: linear-gradient(90deg, var(--accent), var(--accent2));
  -webkit-background-clip: text; background-clip: text; color: transparent; }
.now .big.none { background: none; color: var(--muted); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.chip { padding: 5px 10px; border-radius: 99px; background: var(--card2); font-size: 13px; }
.chip b { font-weight: 650; }

/* fingers */
.fingers { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.finger { display: flex; flex-direction: column; align-items: center; gap: 7px; }
.track { position: relative; width: 100%; height: 150px; border-radius: 14px;
  background: var(--card2); overflow: hidden; }
.fill { position: absolute; left: 0; right: 0; bottom: 0; height: 0%;
  background: linear-gradient(0deg, var(--accent), var(--accent2)); opacity: .55;
  transition: height .08s linear; }
.finger.act .fill { opacity: 1; }
.finger.act .track { box-shadow: 0 0 0 2px var(--accent), 0 0 22px color-mix(in srgb, var(--accent) 60%, transparent); }
.finger.off .track { background: repeating-linear-gradient(45deg, var(--card2) 0 8px, var(--line) 8px 16px); }
.pct { position: absolute; top: 8px; left: 0; right: 0; text-align: center; font-size: 13px;
  font-weight: 650; font-variant-numeric: tabular-nums; }
.fname { font-size: 18px; font-weight: 750; }
.fsub { font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }

/* bars */
.bar { position: relative; height: 12px; border-radius: 99px; background: var(--card2); overflow: hidden; }
.bar > span { position: absolute; top: 0; bottom: 0; left: 0; width: 0;
  background: linear-gradient(90deg, var(--accent), var(--accent2)); border-radius: 99px;
  transition: width .08s linear, left .08s linear; }
.bar.center::after { content: ""; position: absolute; left: 50%; top: -2px; bottom: -2px;
  width: 2px; background: var(--muted); }
.row { display: flex; justify-content: space-between; align-items: baseline; margin: 0 0 7px;
  font-size: 14px; }
.row span:last-child { color: var(--muted); font-variant-numeric: tabular-nums; }
.gap { height: 14px; }

/* keyboard */
.kb { position: relative; height: 92px; display: flex; border-radius: 10px; overflow: hidden; }
.kw { flex: 1; background: #f7f8fb; border-right: 1px solid #c9ced8; position: relative; }
.kw:last-child { border-right: 0; }
.kb .kbk { position: absolute; top: 0; height: 58%; background: #1d2029; border-radius: 0 0 5px 5px; z-index: 2; }
.kw.tg, .kbk.tg { box-shadow: inset 0 -5px 0 var(--accent); }
.kw.on { background: linear-gradient(180deg, #8bb3ff, var(--accent)); }
.kbk.on { background: linear-gradient(180deg, var(--accent2), var(--accent)); }
.kw small { position: absolute; bottom: 4px; left: 0; right: 0; text-align: center;
  font-size: 9.5px; color: #8b92a3; }

/* motion */
.horizon { width: 100%; max-width: 330px; aspect-ratio: 1; display: block; margin: 0 auto; }
.grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.stat { background: var(--card2); border-radius: 14px; padding: 10px; text-align: center; }
.stat b { display: block; font-size: 22px; font-weight: 750; font-variant-numeric: tabular-nums; }
.stat span { font-size: 12px; color: var(--muted); }

/* controls */
.btn { display: flex; align-items: center; justify-content: center; gap: 8px; width: 100%;
  min-height: 52px; padding: 12px 16px; border: 0; border-radius: 15px; background: var(--card2);
  font-weight: 650; font-size: 16px; cursor: pointer; transition: transform .08s, filter .15s; }
.btn:active { transform: scale(.97); filter: brightness(1.15); }
.btn.primary { background: linear-gradient(135deg, var(--accent), var(--accent2)); color: #fff; }
.btn.stop { background: color-mix(in srgb, var(--red) 22%, var(--card2)); color: var(--red); }
.btn.rec.on { background: var(--red); color: #fff; }
.btn.rec .dot { width: 12px; height: 12px; border-radius: 50%; background: var(--red); }
.btn.rec.on .dot { background: #fff; animation: blink 1s infinite; }
.btn:disabled { opacity: .4; }
.two { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.three { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
.three .btn { font-size: 13.5px; min-height: 64px; flex-direction: column; gap: 4px; padding: 8px 4px; }
.field { display: flex; flex-direction: column; gap: 6px; }
.field label { font-size: 13px; color: var(--muted); }
select { appearance: none; -webkit-appearance: none; width: 100%; min-height: 48px; padding: 0 40px 0 14px;
  border: 0; border-radius: 13px; background: var(--card2) url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8'%3E%3Cpath d='M1 1l5 5 5-5' stroke='%238b92a3' stroke-width='2' fill='none'/%3E%3C/svg%3E") no-repeat right 15px center; }
input[type=range] { -webkit-appearance: none; appearance: none; width: 100%; height: 34px; background: none; }
input[type=range]::-webkit-slider-runnable-track { height: 8px; border-radius: 99px;
  background: linear-gradient(90deg, var(--accent) var(--v, 50%), var(--card2) var(--v, 50%)); }
input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 28px; height: 28px;
  margin-top: -10px; border-radius: 50%; background: #fff; box-shadow: 0 2px 8px #0006; }
input[type=range]::-moz-range-track { height: 8px; border-radius: 99px; background: var(--card2); }
input[type=range]::-moz-range-progress { height: 8px; border-radius: 99px; background: var(--accent); }
input[type=range]::-moz-range-thumb { width: 28px; height: 28px; border: 0; border-radius: 50%; background: #fff; }
.switch { display: flex; align-items: center; justify-content: space-between; min-height: 44px; }
.tg-sw { position: relative; width: 52px; height: 32px; border-radius: 99px; background: var(--line);
  border: 0; padding: 0; transition: background .2s; flex: none; }
.tg-sw::after { content: ""; position: absolute; top: 3px; left: 3px; width: 26px; height: 26px;
  border-radius: 50%; background: #fff; transition: transform .2s; box-shadow: 0 1px 4px #0005; }
.tg-sw[aria-checked=true] { background: var(--green); }
.tg-sw[aria-checked=true]::after { transform: translateX(20px); }
.note { font-size: 13px; color: var(--muted); margin: 0; }
.banner { background: color-mix(in srgb, var(--yellow) 18%, var(--card)); color: var(--fg);
  border-radius: 14px; padding: 12px 14px; font-size: 14px; display: none; }

/* health */
.hl { display: flex; gap: 12px; padding: 11px 0; border-bottom: 1px solid var(--line); }
.hl:last-child { border-bottom: 0; }
.hl i { width: 11px; height: 11px; border-radius: 50%; margin-top: 5px; flex: none; }
.hl b { display: block; font-size: 15px; }
.hl span { font-size: 13px; color: var(--muted); }

/* tab bar */
nav { position: fixed; left: 0; right: 0; bottom: 0; z-index: 6; display: flex;
  padding: 6px 8px calc(var(--safe-b) + 6px);
  background: color-mix(in srgb, var(--card) 88%, transparent);
  backdrop-filter: blur(18px); -webkit-backdrop-filter: blur(18px); border-top: 1px solid var(--line); }
nav button { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px;
  padding: 6px 0; border: 0; background: none; color: var(--muted); font-size: 11px; font-weight: 600; }
nav button svg { width: 25px; height: 25px; }
nav button.on { color: var(--accent); }

.toast { position: fixed; left: 50%; bottom: calc(var(--safe-b) + 84px); transform: translate(-50%, 20px);
  background: var(--fg); color: var(--bg); padding: 10px 16px; border-radius: 12px; font-size: 14px;
  opacity: 0; pointer-events: none; transition: .25s; max-width: 90vw; text-align: center; z-index: 9; }
.toast.show { opacity: 1; transform: translate(-50%, 0); }
@media (min-width: 700px) { main { max-width: 620px; margin: 0 auto; width: 100%; } }
</style>
</head>
<body>
<header class="top">
  <img class="logo" src="/icon.svg" alt="">
  <div class="ttl"><h1>AirBeats</h1><p id="sub">Connecting to the desktop app…</p></div>
  <div class="pill wait" id="pill"><i></i><span>…</span></div>
</header>

<main>
  <!-- ================= PLAY ================= -->
  <section id="p-play" class="on">
    <div class="card">
      <div class="now"><div><h2 style="margin:0 0 4px">Now playing</h2>
        <div class="big none" id="held">—</div></div></div>
      <div class="chips">
        <span class="chip">Gesture <b id="gest">—</b></span>
        <span class="chip">Mode <b id="mode">—</b></span>
        <span class="chip">Scale <b id="scale">—</b></span>
        <span class="chip">Octave <b id="oct">0</b></span>
      </div>
    </div>
    <div class="card" id="fcard">
      <h2>Fingers</h2>
      <div class="fingers" id="fingers"></div>
    </div>
    <div class="card">
      <div class="row"><span>Pressure (velocity)</span><span id="presv">0 %</span></div>
      <div class="bar"><span id="pres"></span></div>
    </div>
    <div class="card">
      <h2>Keyboard</h2>
      <div class="kb" id="kb"></div>
    </div>
  </section>

  <!-- ================= MOTION ================= -->
  <section id="p-motion">
    <div class="card"><canvas class="horizon" id="hz" width="660" height="660"></canvas></div>
    <div class="card grid">
      <div class="stat"><b id="roll">0°</b><span>Roll</span></div>
      <div class="stat"><b id="pitch">0°</b><span>Pitch</span></div>
      <div class="stat"><b id="yaw">0°</b><span>Yaw (drifts)</span></div>
      <div class="stat"><b id="acc">0.00</b><span>|a| (g)</span></div>
      <div class="stat"><b id="gyro">0</b><span>°/s</span></div>
      <div class="stat"><b id="mov">—</b><span>Hand</span></div>
    </div>
    <div class="card">
      <div class="row"><span>Pitch bend</span><span id="bendv">0</span></div>
      <div class="bar center"><span id="bend"></span></div>
      <div class="gap"></div>
      <div class="row"><span>Modulation</span><span id="modv">0</span></div>
      <div class="bar"><span id="modb"></span></div>
    </div>
  </section>

  <!-- ================= CONTROL ================= -->
  <section id="p-control">
    <div class="banner" id="ro">Control from the phone is switched off in the desktop app
      (Phone tab). You can still watch.</div>
    <div class="card" style="display:flex;flex-direction:column;gap:10px">
      <button class="btn primary" id="b-conn" data-c="connect">Connect glove</button>
      <button class="btn rec" id="b-rec" data-c="record"><span class="dot"></span><span>Record</span></button>
    </div>
    <div class="card" style="display:flex;flex-direction:column;gap:14px">
      <div class="field"><div class="row" style="margin:0"><span>Volume</span><span id="volv">–</span></div>
        <input type="range" id="vol" min="0" max="100" step="1" aria-label="Volume"></div>
      <div class="field"><label for="inst">Instrument</label><select id="inst"></select></div>
      <div class="field"><label for="scl">Scale</label><select id="scl"></select></div>
      <div class="switch"><span>Tilt picks the scale</span>
        <button class="tg-sw" id="tilt" role="switch" aria-checked="false" aria-label="Tilt picks the scale"></button></div>
    </div>
    <div class="three">
      <button class="btn" data-c="tone"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>Test tone</button>
      <button class="btn" data-c="rezero"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/></svg>Re-zero IMU</button>
      <button class="btn stop" data-c="panic"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M11 5L6 9H2v6h4l5 4zM22 9l-6 6M16 9l6 6"/></svg>All notes off</button>
    </div>
    <p class="note" style="text-align:center">Re-zero: hold the hand still in the neutral pose for 1 s.</p>
  </section>

  <!-- ================= HEALTH ================= -->
  <section id="p-health">
    <div class="card grid" id="link">
      <div class="stat"><b id="lr">–</b><span>Hz</span></div>
      <div class="stat"><b id="ll">–</b><span>% lost</span></div>
      <div class="stat"><b id="lc">–</b><span>% corrupt</span></div>
    </div>
    <div class="card" id="health"><p class="note">Waiting for the desktop app…</p></div>
  </section>
</main>

<nav>
  <button class="on" data-p="play" aria-label="Play"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>Play</button>
  <button data-p="motion" aria-label="Motion"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M3.5 14.5l17-5"/></svg>Motion</button>
  <button data-p="control" aria-label="Controls"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/></svg>Controls</button>
  <button data-p="health" aria-label="Health"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>Health</button>
</nav>
<div class="toast" id="toast"></div>

<script>
"use strict";
const $ = id => document.getElementById(id);
const NAMES = ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"];
const nn = m => NAMES[m % 12] + (Math.floor(m / 12) - 1);
const COLORS = {"#2ecc71": "var(--green)", "#f1c40f": "var(--yellow)", "#e74c3c": "var(--red)", "#7f8c8d": "var(--grey)"};
let S = null, control = true, lastMsg = 0, busyUntil = {};

/* ---- tabs ---- */
function showTab(name) {
  const b = document.querySelector(`nav button[data-p="${name}"]`);
  if (!b) return;
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll("section").forEach(s => s.classList.toggle("on", s.id === "p-" + name));
  document.querySelector("main").scrollTop = 0;
  if (name === "motion") drawHorizon();
  history.replaceState(null, "", "#" + name);
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => showTab(b.dataset.p));

/* ---- fingers + keyboard (built once) ---- */
const fingerEls = [0,1,2,3].map(i => {
  const d = document.createElement("div");
  d.className = "finger";
  d.innerHTML = `<div class="track"><div class="fill"></div><div class="pct">0%</div></div>
    <div class="fname">–</div><div class="fsub">Finger ${i + 1}</div>`;
  $("fingers").appendChild(d);
  return {root: d, fill: d.querySelector(".fill"), pct: d.querySelector(".pct"),
          name: d.querySelector(".fname"), sub: d.querySelector(".fsub")};
});
const LO = 60, HI = 84, keys = {};
(function buildKeys() {
  const whites = [];
  for (let m = LO; m <= HI; m++) if (![1,3,6,8,10].includes(m % 12)) whites.push(m);
  const w = 100 / whites.length;
  whites.forEach(m => {
    const k = document.createElement("div");
    k.className = "kw";
    if (m % 12 === 0) k.innerHTML = `<small>${nn(m)}</small>`;
    $("kb").appendChild(k); keys[m] = k;
  });
  for (let m = LO; m <= HI; m++) if ([1,3,6,8,10].includes(m % 12)) {
    const k = document.createElement("div");
    k.className = "kbk";
    const left = whites.indexOf(m - 1);
    k.style.left = `calc(${(left + 1) * w}% - ${w * 0.3}%)`;
    k.style.width = (w * 0.6) + "%";
    $("kb").appendChild(k); keys[m] = k;
  }
})();

/* ---- connection to the desktop app ---- */
function pill(cls, text) { const p = $("pill"); p.className = "pill " + cls; p.lastChild.textContent = text; }
function connect() {
  const es = new EventSource("/api/stream");
  es.onmessage = e => { lastMsg = Date.now(); try { render(JSON.parse(e.data)); } catch (_) {} };
  es.onerror = () => { pill("bad", "Offline"); $("sub").textContent = "Lost the desktop app, retrying…"; };
}
fetch("/api/meta").then(r => r.json()).then(m => {
  control = m.control !== false;
  fill($("inst"), m.instruments || []); fill($("scl"), m.scales || []);
  if (S) render(S);
}).catch(() => {});
function fill(sel, items) { sel.innerHTML = ""; items.forEach(v => sel.add(new Option(v, v))); }
setInterval(() => { if (lastMsg && Date.now() - lastMsg > 25000) pill("bad", "Offline"); }, 3000);
connect();

/* ---- render ---- */
function setBar(el, frac) { el.style.width = Math.max(0, Math.min(1, frac)) * 100 + "%"; }
function isBusy(k) { return (busyUntil[k] || 0) > Date.now(); }

function render(s) {
  if (!s || !s.status) return;
  S = s;
  const st = s.status;
  pill(st === "live" ? "live" : st === "replay" ? "live" : st === "connecting" ? "wait" : "bad",
       {live: "Live", replay: "Replay", connecting: "Connecting", failed: "Failed"}[st] || "Idle");
  $("sub").textContent = s.status_text || (st === "disconnected" ? "Glove not connected" : st);
  control = s.control !== false;

  /* play */
  const playing = st === "live" || st === "replay";
  $("fcard").classList.toggle("dim", !s.has_data);
  const held = s.held || [];
  const h = $("held");
  h.textContent = held.length ? held.map(nn).join("  ") : "—";
  h.classList.toggle("none", !held.length);
  $("gest").textContent = (s.gesture || "—").replace(/_/g, " ").toLowerCase();
  $("mode").textContent = s.mode || "—";
  $("scale").textContent = s.scale || "—";
  $("oct").textContent = (s.octave > 0 ? "+" : "") + (s.octave || 0);
  (s.fingers || []).forEach((f, i) => {
    const e = fingerEls[i]; if (!e) return;
    const p = Math.round((f.pct || 0) * 100);
    e.fill.style.height = Math.max(0, Math.min(100, p)) + "%";
    e.pct.textContent = f.floating ? "" : p + "%";
    e.root.classList.toggle("act", !!f.active);
    e.root.classList.toggle("off", !!f.floating);
    e.name.textContent = f.floating || f.note == null ? "–" : nn(f.note);
    e.sub.textContent = f.floating ? "no sensor"
      : f.knn != null ? `KNN ${Math.round(f.knn * 100)}%` : `Finger ${i + 1}`;
  });
  const pr = s.pressure || 0;
  setBar($("pres"), pr); $("presv").textContent = Math.round(pr * 100) + " %";
  const tg = new Set((s.fingers || []).map(f => f.note)), on = new Set(held);
  for (const m in keys) { keys[m].classList.toggle("on", on.has(+m)); keys[m].classList.toggle("tg", tg.has(+m)); }

  /* motion */
  $("roll").textContent = Math.round(s.roll || 0) + "°";
  $("pitch").textContent = Math.round(s.pitch || 0) + "°";
  $("yaw").textContent = Math.round(s.yaw || 0) + "°";
  $("acc").textContent = (s.accel || 0).toFixed(2);
  $("gyro").textContent = Math.round(s.gyro || 0);
  $("mov").textContent = s.has_data ? (s.moving ? "moving" : "still") : "—";
  const b = (s.bend || 0) / 8192, bar = $("bend");
  bar.style.left = (b < 0 ? 50 + b * 50 : 50) + "%"; bar.style.width = Math.abs(b) * 50 + "%";
  $("bendv").textContent = s.bend || 0;
  setBar($("modb"), (s.mod || 0) / 127); $("modv").textContent = s.mod || 0;
  if (document.querySelector("#p-motion.on")) drawHorizon();

  /* controls */
  $("ro").style.display = control ? "none" : "block";
  document.querySelectorAll("#p-control button, #p-control select, #p-control input")
    .forEach(el => el.disabled = !control);
  const cb = $("b-conn");
  if (st === "live" || st === "connecting") {
    cb.textContent = st === "connecting" ? "Connecting… (tap to cancel)" : "Disconnect glove";
    cb.className = "btn stop"; cb.dataset.c = "disconnect";
  } else if (st === "replay") {
    cb.textContent = "Stop replay"; cb.className = "btn stop"; cb.dataset.c = "disconnect";
  } else {
    cb.textContent = st === "failed" ? "Connect glove (last try failed)" : "Connect glove";
    cb.className = "btn primary"; cb.dataset.c = "connect";
  }
  const rb = $("b-rec");
  rb.classList.toggle("on", !!s.recording);
  rb.lastChild.textContent = s.recording ? `Stop recording · ${s.rows || 0} rows` : "Record";
  if (!isBusy("vol") && document.activeElement !== $("vol")) setVol(s.volume);
  if (!isBusy("inst") && document.activeElement !== $("inst") && s.instrument) $("inst").value = s.instrument;
  if (!isBusy("scl") && document.activeElement !== $("scl") && s.scale_choice) $("scl").value = s.scale_choice;
  if (!isBusy("tilt")) $("tilt").setAttribute("aria-checked", !!s.tilt);

  /* health */
  const l = s.link;
  $("lr").textContent = l ? l.rate.toFixed(1) : "–";
  $("ll").textContent = l ? l.loss.toFixed(1) : "–";
  $("lc").textContent = l ? l.corrupt.toFixed(1) : "–";
  const hc = $("health");
  if (s.health && s.health.length) {
    if (hc.children.length !== s.health.length || !hc.querySelector(".hl")) {
      hc.innerHTML = "";
      s.health.forEach(() => { const d = document.createElement("div"); d.className = "hl";
        d.innerHTML = "<i></i><div><b></b><span></span></div>"; hc.appendChild(d); });
    }
    s.health.forEach((x, i) => { const d = hc.children[i];
      d.querySelector("i").style.background = COLORS[x.color] || x.color;
      d.querySelector("b").textContent = x.name; d.querySelector("span").textContent = x.text; });
  }
}

/* ---- artificial horizon ---- */
function drawHorizon() {
  const c = $("hz"), g = c.getContext("2d"), W = c.width, R = W / 2 - 16;
  const cs = getComputedStyle(document.documentElement);
  const roll = (S && S.roll || 0) * Math.PI / 180, pitch = S && S.pitch || 0;
  g.clearRect(0, 0, W, W);
  g.save(); g.translate(W / 2, W / 2);
  g.beginPath(); g.arc(0, 0, R, 0, 2 * Math.PI); g.clip();
  g.rotate(-roll);
  const off = Math.max(-R, Math.min(R, pitch * R / 60));
  g.fillStyle = "#3b6fd8"; g.fillRect(-W, -W * 2 + off, W * 2, W * 2);
  g.fillStyle = "#7a5530"; g.fillRect(-W, off, W * 2, W * 2);
  g.strokeStyle = "#fff"; g.lineWidth = 4; g.beginPath(); g.moveTo(-W, off); g.lineTo(W, off); g.stroke();
  g.lineWidth = 2; g.font = "600 22px system-ui"; g.fillStyle = "#fff"; g.textAlign = "left";
  for (let a = -60; a <= 60; a += 15) { if (!a) continue;
    const y = off - a * R / 60, w = a % 30 ? 40 : 80;
    g.beginPath(); g.moveTo(-w / 2, y); g.lineTo(w / 2, y); g.stroke();
    if (!(a % 30)) g.fillText(Math.abs(a), w / 2 + 8, y + 8); }
  g.restore();
  g.save(); g.translate(W / 2, W / 2);
  g.strokeStyle = cs.getPropertyValue("--line"); g.lineWidth = 10;
  g.beginPath(); g.arc(0, 0, R + 4, 0, 2 * Math.PI); g.stroke();
  g.strokeStyle = "#ffcc33"; g.lineWidth = 8; g.lineCap = "round";
  g.beginPath(); g.moveTo(-120, 0); g.lineTo(-40, 0); g.lineTo(-20, 20); g.moveTo(120, 0);
  g.lineTo(40, 0); g.lineTo(20, 20); g.stroke();
  g.fillStyle = "#ffcc33"; g.beginPath(); g.arc(0, 0, 7, 0, 2 * Math.PI); g.fill();
  g.restore();
}
drawHorizon();
if (location.hash) showTab(location.hash.slice(1));

/* ---- commands ---- */
let toastT;
function toast(t) { const e = $("toast"); e.textContent = t; e.classList.add("show");
  clearTimeout(toastT); toastT = setTimeout(() => e.classList.remove("show"), 2200); }
async function send(cmd, value) {
  if (navigator.vibrate) navigator.vibrate(8);
  try {
    const r = await fetch("/api/cmd", {method: "POST", headers: {"Content-Type": "application/json"},
                                       body: JSON.stringify({cmd, value})});
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || "The app refused that."); }
  } catch (_) { toast("Desktop app not reachable."); }
}
document.querySelectorAll("[data-c]").forEach(b => b.addEventListener("click", () => {
  const c = b.dataset.c;
  if (c === "record") return send("record", !(S && S.recording));
  send(c);
  if (c === "rezero") toast("Hold the hand still in the neutral pose…");
  if (c === "tone") toast("Playing middle C on the PC");
}));
function setVol(v) { if (v == null) return; $("vol").value = v; $("vol").style.setProperty("--v", v + "%");
  $("volv").textContent = v + " %"; }
let volT = 0;
$("vol").addEventListener("input", e => {
  const v = +e.target.value; setVol(v); busyUntil.vol = Date.now() + 800;
  const now = Date.now(); if (now - volT > 90) { volT = now; send("volume", v); }
});
$("vol").addEventListener("change", e => { busyUntil.vol = Date.now() + 800; send("volume", +e.target.value); });
$("inst").addEventListener("change", e => { busyUntil.inst = Date.now() + 1000; send("instrument", e.target.value); });
$("scl").addEventListener("change", e => { busyUntil.scl = Date.now() + 1000; send("scale", e.target.value); });
$("tilt").addEventListener("click", e => { const on = e.currentTarget.getAttribute("aria-checked") !== "true";
  e.currentTarget.setAttribute("aria-checked", on); busyUntil.tilt = Date.now() + 1000; send("tilt", on); });
</script>
</body>
</html>
"""
