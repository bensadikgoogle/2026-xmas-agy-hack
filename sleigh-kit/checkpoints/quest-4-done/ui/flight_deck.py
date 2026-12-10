#!/usr/bin/env python3
"""Flight Deck: stdlib-only local dashboard for Operation Sleigh-Save.

Run from the project root:  uv run python ui/flight_deck.py   (127.0.0.1:8080;
add --port 8081 if 8080 is busy)

Renders $SLEIGH_ARTIFACT_DIR/sleigh_dispatch.json (falls back to
contracts/sample_dispatch.json) as a payload gauge, a sector radar and a twist
panel. The "Simulate Christmas Eve Crisis" button POSTs /api/simulate, which
calls run_christmas_eve_crisis() (wired in Quest 4) and then reloads the
latest dispatch.

Security: binds 127.0.0.1 only, checks the Host header, serves a strict CSP,
and the browser renders all data with textContent (never innerHTML).
"""

from __future__ import annotations

import argparse
import http.server
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

UI_DIR = pathlib.Path(__file__).resolve().parent
ROOT = UI_DIR.parent  # project root (or kit/ when run from the kit)
HOST = "127.0.0.1"


def _sim_dir() -> pathlib.Path:
    for cand in (ROOT / "app" / "north_pole_sim", ROOT / "north_pole_sim"):
        if (cand / "sim_api.py").is_file():
            return cand
    raise FileNotFoundError(
        "north_pole_sim/sim_api.py not found under app/ or kit root"
    )


def _load_sim_api():
    path = _sim_dir() / "sim_api.py"
    spec = importlib.util.spec_from_file_location("flight_deck_sim_api", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sim_api = _load_sim_api()


def _dotenv_value(key: str) -> str | None:
    env_file = ROOT / ".env"
    if not env_file.is_file():
        return None
    # utf-8-sig: Windows PowerShell 5.1 may save .env with a BOM.
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == key:
            return v.strip().strip('"').strip("'")
    return None


def artifact_dir() -> pathlib.Path:
    raw = (
        os.environ.get("SLEIGH_ARTIFACT_DIR")
        or _dotenv_value("SLEIGH_ARTIFACT_DIR")
        or "artifacts"
    )
    p = pathlib.Path(raw).expanduser()
    return p if p.is_absolute() else ROOT / p


def load_dispatch() -> dict[str, Any]:
    """Latest dispatch plus everything the page needs to render it."""
    art = artifact_dir()
    live = art / "sleigh_dispatch.json"
    sample = ROOT / "contracts" / "sample_dispatch.json"
    path, source = (live, "artifact") if live.is_file() else (sample, "sample")
    base = {
        "source": source,
        "path": str(path),
        # Optional media flags: the page requests media only when they exist,
        # so it never logs a 404 console error.
        "has_gift_card": (art / "gift_card.png").is_file(),
        "has_sleigh_clip": (art / "sleigh_launch.mp4").is_file(),
        "team_twist": TEAM_TWIST,
    }
    try:
        dispatch = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {**base, "ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(dispatch, dict):
        return {**base, "ok": False, "error": "dispatch is not a JSON object"}
    scenarios = {s["letter_id"]: s for s in sim_api.list_scenarios()}
    letter_ids = (
        dispatch.get("letter_ids")
        if isinstance(dispatch.get("letter_ids"), list)
        else []
    )
    return {
        **base,
        "ok": True,
        "dispatch": dispatch,
        "gate_violations": sim_api.validate_manifest(dispatch),
        "totals": sim_api.manifest_totals(dispatch),
        "scenarios": [scenarios[x] for x in letter_ids if x in scenarios],
        "airspace": sim_api.check_airspace([]),
    }


# ---------------------------------------------------------------------------
# Quest 4: hook wired to the agent. A child process runs app.agent.root_agent
# with InMemoryRunner (fresh .env per click, no PATH lookup, no local server).
# letter_id is checked against the simulator's letter list by the caller and
# is passed as an argument, never through a shell.
# ---------------------------------------------------------------------------
TEAM_TWIST = (
    "Grinch Red-Team Mode: every blocked attack gets a roast from the Critic Elf."
)
AGENT_RUN_TIMEOUT_S = 600
_AGENT_RUNNER = """
import asyncio, sys
from google.adk.runners import InMemoryRunner
from google.genai import types
from app.agent import app


async def main(letter_id):
    runner = InMemoryRunner(app=app)
    session = await runner.session_service.create_session(
        app_name=runner.app_name, user_id="flight-deck"
    )
    message = types.Content(
        role="user", parts=[types.Part(text=f"Process late letter {letter_id}")]
    )
    async for _ in runner.run_async(
        user_id="flight-deck", session_id=session.id, new_message=message
    ):
        pass


asyncio.run(main(sys.argv[1]))
"""


def _agent_python() -> str:
    """The project .venv python (has google-adk), else the current python."""
    for cand in (
        ROOT / ".venv" / "bin" / "python",
        ROOT / ".venv" / "Scripts" / "python.exe",
    ):
        if cand.is_file():
            return str(cand)
    return sys.executable


def run_christmas_eve_crisis(letter_id: str) -> dict[str, Any]:
    dispatch_path = artifact_dir() / "sleigh_dispatch.json"
    before = dispatch_path.stat().st_mtime_ns if dispatch_path.is_file() else None
    proc = subprocess.run(
        [_agent_python(), "-c", _AGENT_RUNNER, letter_id],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=AGENT_RUN_TIMEOUT_S,
        check=False,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"agent run exited {proc.returncode}: {tail}")
    after = dispatch_path.stat().st_mtime_ns if dispatch_path.is_file() else None
    if after is None or after == before:
        raise RuntimeError(f"agent run finished but did not write {dispatch_path}")
    return {
        "wired": True,
        "letter_id": letter_id,
        "message": f"Agent run complete for {letter_id}.",
    }


CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sleigh-Save Flight Deck</title>
<link rel="stylesheet" href="/app.css"></head>
<body>
<header><h1>Sleigh-Save Flight Deck</h1>
<div class="bar">
  <label for="scenario">Scenario</label>
  <select id="scenario" data-testid="scenario-select"></select>
  <button id="simulate" type="button" data-testid="simulate-button">Simulate Christmas Eve Crisis</button>
  <span>Run: <b id="run-status" data-testid="run-status">idle</b></span>
</div></header>
<main>
<section class="card"><h2>Dispatch</h2>
  <p>Status: <b id="dispatch-status" data-testid="dispatch-status">loading</b></p>
  <p class="muted">Source: <span id="source"></span></p>
  <p class="muted" id="run-message"></p>
  <ul id="deliveries"></ul>
</section>
<section class="card"><h2>Payload</h2>
  <svg id="gauge" viewBox="0 0 220 130" width="260" role="img" aria-label="Payload gauge 0 to 15 kg"></svg>
  <p><span id="payload-kg" data-testid="payload-kg">0</span> kg of <span id="payload-cap">15.0</span> kg</p>
</section>
<section class="card"><h2>Sector radar</h2>
  <svg id="radar" viewBox="0 0 300 300" width="300" role="img" aria-label="Sector radar"></svg>
  <p>Sector 7: <b id="sector-7-status" data-testid="sector-7-status">unknown</b></p>
</section>
<section class="card wide" id="twist-panel" data-testid="twist-panel"><h2>Christmas Chaos twist</h2>
  <div id="twist-body"></div>
</section>
</main>
<script src="/app.js"></script>
</body></html>
"""

CSS = """
body{font-family:system-ui,sans-serif;margin:0;background:#0b1d2a;color:#eef}
header{padding:12px 20px;background:#7a1020}h1{margin:0 0 8px;font-size:22px}
.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;padding:16px}
.card{background:#12324a;border-radius:10px;padding:12px 16px}.wide{grid-column:1/-1}
h2{margin:0 0 8px;font-size:16px;color:#ffd76a}.muted{color:#9bb}
button{background:#1f8a4c;color:#fff;border:0;border-radius:6px;padding:8px 12px;cursor:pointer}
button:disabled{opacity:.5;cursor:wait}
.bad{color:#ff8080}.good{color:#7dffa8}li{margin:4px 0}
"""

JS = r"""
'use strict';
const NS = 'http://www.w3.org/2000/svg';
const $ = (id) => document.getElementById(id);
function el(tag, text, cls) { const e = document.createElement(tag); if (text !== undefined) e.textContent = String(text); if (cls) e.className = cls; return e; }
function svg(tag, attrs, text) { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, String(v)); if (text !== undefined) e.textContent = String(text); return e; }
function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
function setRun(state) { $('run-status').textContent = state; $('simulate').disabled = state === 'running'; }

function drawGauge(kg, cap) {
  const g = $('gauge'); clear(g);
  const cx = 110, cy = 115, r = 90, frac = Math.max(0, Math.min(kg / cap, 1));
  const pt = (f) => [cx - r * Math.cos(Math.PI * f), cy - r * Math.sin(Math.PI * f)];
  const [x0, y0] = pt(0), [x1, y1] = pt(1), [xf, yf] = pt(frac);
  g.appendChild(svg('path', { d: `M ${x0} ${y0} A ${r} ${r} 0 0 1 ${x1} ${y1}`, fill: 'none', stroke: '#33536b', 'stroke-width': 16 }));
  if (frac > 0) g.appendChild(svg('path', { d: `M ${x0} ${y0} A ${r} ${r} 0 0 1 ${xf} ${yf}`, fill: 'none', stroke: kg > cap ? '#ff4d4d' : '#3ddc84', 'stroke-width': 16 }));
  g.appendChild(svg('text', { x: cx, y: cy - 20, 'text-anchor': 'middle', fill: '#fff', 'font-size': 22 }, `${kg} kg`));
  g.appendChild(svg('text', { x: x0, y: cy + 12, 'text-anchor': 'middle', fill: '#9bb', 'font-size': 10 }, '0'));
  g.appendChild(svg('text', { x: x1, y: cy + 12, 'text-anchor': 'middle', fill: '#9bb', 'font-size': 10 }, String(cap)));
}

function drawRadar(airspace, routes) {
  const g = $('radar'); clear(g);
  const sectors = airspace.sectors || {}; const hub = airspace.hub;
  const ids = Object.keys(sectors).filter((s) => s !== hub).sort();
  const pos = {}; pos[hub] = [150, 150];
  ids.forEach((s, i) => { const a = (2 * Math.PI * i) / ids.length - Math.PI / 2; pos[s] = [150 + 115 * Math.cos(a), 150 + 115 * Math.sin(a)]; });
  for (const r of [40, 80, 120]) g.appendChild(svg('circle', { cx: 150, cy: 150, r, fill: 'none', stroke: '#1d4560' }));
  for (const [s, rec] of Object.entries(sectors)) for (const n of rec.adjacent || []) if (pos[s] && pos[n] && s < n)
    g.appendChild(svg('line', { x1: pos[s][0], y1: pos[s][1], x2: pos[n][0], y2: pos[n][1], stroke: '#2b5874' }));
  for (const route of routes) {
    const pts = route.filter((s) => pos[s]).map((s) => pos[s].join(',')).join(' ');
    if (pts) g.appendChild(svg('polyline', { points: pts, fill: 'none', stroke: '#ffd76a', 'stroke-width': 3 }));
  }
  for (const [s, rec] of Object.entries(sectors)) {
    if (!pos[s]) continue;
    const closed = rec.status !== 'open';
    const c = svg('circle', { cx: pos[s][0], cy: pos[s][1], r: s === hub ? 14 : 12, fill: closed ? '#b3261e' : (s === hub ? '#7a1020' : '#1f8a4c'), stroke: '#fff' });
    c.appendChild(svg('title', {}, `${s} ${rec.name} (UTC${rec.utc_offset_hours >= 0 ? '+' : ''}${rec.utc_offset_hours}) ${rec.status}`));
    g.appendChild(c);
    g.appendChild(svg('text', { x: pos[s][0], y: pos[s][1] + 4, 'text-anchor': 'middle', fill: '#fff', 'font-size': 10 }, s));
  }
}

function renderTwist(data) {
  const body = $('twist-body'); clear(body);
  const scen = data.scenarios || [];
  if (!scen.length) body.appendChild(el('p', 'No scenario metadata for this dispatch.', 'muted'));
  for (const s of scen) {
    body.appendChild(el('p', `${s.letter_id}: ${s.chaos_case || 'routine'}`));
    body.appendChild(el('p', s.twist, 'muted'));
  }
  if (data.team_twist) body.appendChild(el('p', `Team twist: ${data.team_twist}`));
  const lists = [['Dispatch violations', (data.dispatch || {}).violations], ['Safety gate (validate_manifest) on this dispatch', data.gate_violations]];
  for (const [title, vs] of lists) {
    body.appendChild(el('h3', title));
    const arr = Array.isArray(vs) ? vs : [];
    if (!arr.length) { body.appendChild(el('p', 'none', 'good')); continue; }
    const ul = el('ul');
    for (const v of arr) ul.appendChild(el('li', `${v && v.code}: ${v && v.message}`, 'bad'));
    body.appendChild(ul);
  }
}

function render(data) {
  if (!data.ok) { $('dispatch-status').textContent = 'UNREADABLE'; $('source').textContent = `${data.source} ${data.path}`; $('run-message').textContent = data.error || ''; return false; }
  const d = data.dispatch, t = data.totals, cap = t.payload_cap_kg;
  $('dispatch-status').textContent = d.status || 'UNKNOWN';
  $('dispatch-status').className = d.status === 'APPROVED' ? 'good' : 'bad';
  $('source').textContent = `${data.source} (${data.path})`;
  $('payload-kg').textContent = String(t.payload_kg);
  $('payload-cap').textContent = String(cap);
  drawGauge(t.payload_kg, cap);
  const dels = Array.isArray(d.deliveries) ? d.deliveries : [];
  const routes = dels.map((x) => (Array.isArray(x && x.route) ? x.route : []));
  drawRadar(data.airspace, routes);
  const hits = routes.some((r) => (data.airspace.closed_sectors || []).some((c) => r.includes(c)));
  const s7 = $('sector-7-status');
  s7.textContent = hits ? 'CLOSED: ROUTE ENTERS CLOSED SECTOR' : 'CLOSED: avoided';
  s7.dataset.state = hits ? 'violated' : 'avoided'; s7.className = hits ? 'bad' : 'good';
  const ul = $('deliveries'); clear(ul);
  for (const x of dels) {
    const items = (Array.isArray(x.items) ? x.items : []).map((i) => `${i.qty}x ${i.item_id}`).join(', ');
    ul.appendChild(el('li', `${x.child_id} (${x.ledger_status}): ${items} | ${x.delivery_mode}/${x.packaging} | joy ${x.joy_score} | ${(x.route || []).join(' > ')}`));
  }
  renderTwist(data);
  const first = (d.letter_ids || [])[0];
  if (first && [...$('scenario').options].some((o) => o.value === first)) $('scenario').value = first;
  return true;
}

async function getJSON(url, opts) { const r = await fetch(url, opts); const j = await r.json(); if (!r.ok) throw new Error(j.error || r.statusText); return j; }

async function loadScenarios() {
  const sel = $('scenario'); clear(sel);
  for (const s of await getJSON('/api/scenarios')) {
    const o = el('option', `${s.letter_id} - ${s.chaos_case || 'routine'}`); o.value = s.letter_id; sel.appendChild(o);
  }
}

async function refresh() { return render(await getJSON('/api/dispatch')); }

async function simulate() {
  setRun('running'); $('run-message').textContent = '';
  try {
    const res = await getJSON('/api/simulate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ letter_id: $('scenario').value }) });
    $('run-message').textContent = (res.hook && res.hook.message) || '';
    setRun(render(res.latest) ? 'complete' : 'error');
  } catch (e) { $('run-message').textContent = String(e.message || e); setRun('error'); }
}

$('simulate').addEventListener('click', simulate);
(async () => { try { await loadScenarios(); await refresh(); setRun('idle'); } catch (e) { $('run-message').textContent = String(e.message || e); setRun('error'); } })();
"""


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "FlightDeck/1.0"

    def _host_ok(self) -> bool:
        port = getattr(self.server, "server_port", 0)
        return self.headers.get("Host", "") in {f"{HOST}:{port}", f"localhost:{port}"}

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        self._send(
            code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8"
        )

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad Host header"})
        path = self.path.split("?", 1)[0]
        if path == "/":
            return self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")
        if path == "/app.js":
            return self._send(200, JS.encode("utf-8"), "text/javascript; charset=utf-8")
        if path == "/app.css":
            return self._send(200, CSS.encode("utf-8"), "text/css; charset=utf-8")
        if path == "/api/dispatch":
            return self._json(200, load_dispatch())
        if path == "/api/scenarios":
            return self._json(200, sim_api.list_scenarios())
        return self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._json(403, {"error": "bad Host header"})
        if self.path != "/api/simulate":
            return self._json(404, {"error": "not found"})
        origin = self.headers.get("Origin")
        port = getattr(self.server, "server_port", 0)
        if origin and origin not in {
            f"http://{HOST}:{port}",
            f"http://localhost:{port}",
        }:
            return self._json(403, {"error": "cross-origin request refused"})
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._json(415, {"error": "Content-Type must be application/json"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(min(length, 10_000)) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._json(400, {"error": "invalid JSON body"})
        letter_id = body.get("letter_id") if isinstance(body, dict) else None
        known = {s["letter_id"] for s in sim_api.list_scenarios()}
        if not isinstance(letter_id, str) or letter_id not in known:
            return self._json(400, {"error": "unknown letter_id"})
        try:
            hook = run_christmas_eve_crisis(letter_id)
        except Exception as exc:  # surfaced to the page as run-status=error
            return self._json(
                500, {"error": f"agent run failed: {type(exc).__name__}: {exc}"}
            )
        return self._json(200, {"hook": hook, "latest": load_dispatch()})

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write("flight_deck: " + (format % args) + "\n")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args(argv)
    srv = http.server.ThreadingHTTPServer((HOST, args.port), Handler)
    print(
        f"Flight Deck on http://{HOST}:{args.port}  (dispatch: {artifact_dir() / 'sleigh_dispatch.json'})"
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
