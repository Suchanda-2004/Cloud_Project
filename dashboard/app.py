import os
import sqlite3
from datetime import datetime, timezone

from flask import Flask, request, jsonify, Response, g

app = Flask(__name__)
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitor.db")
API_KEY = os.environ.get("API_KEY", "change-me-secret")
SLA_TARGET = 99.9   # percent
HISTORY = 720       # checks per site sent to the browser (12 hours at 1 check/min)


# ---------------------------------------------------------------- database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(DB) as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                status_code INTEGER,
                response_ms REAL,
                is_up INTEGER NOT NULL,
                ts TEXT NOT NULL
            )"""
        )
        c.execute("CREATE INDEX IF NOT EXISTS idx_checks_url ON checks(url, id)")


init_db()


# --------------------------------------------------------------------- API
@app.route("/api/report", methods=["POST"])
def report():
    if request.headers.get("X-API-Key") != API_KEY:
        return jsonify(error="unauthorized"), 401
    d = request.get_json(silent=True) or {}
    try:
        url = d["url"]
        is_up = 1 if d["is_up"] else 0
        ts = d.get("ts") or datetime.now(timezone.utc).isoformat()
        status = int(d.get("status_code", 0))
        ms = float(d.get("response_ms", 0))
    except (KeyError, ValueError, TypeError):
        return jsonify(error="bad payload"), 400
    db = get_db()
    db.execute(
        "INSERT INTO checks (url, status_code, response_ms, is_up, ts) VALUES (?,?,?,?,?)",
        (url, status, ms, is_up, ts),
    )
    db.commit()
    return jsonify(ok=True)


def downtime_records(rows):
    """Turn consecutive failed checks into outage records (newest first)."""
    recs, start = [], None
    for r in rows:
        if not r["is_up"] and start is None:
            start = r["ts"]
        elif r["is_up"] and start is not None:
            recs.append((start, r["ts"]))
            start = None
    if start is not None:
        recs.append((start, None))  # still down
    now = datetime.now(timezone.utc)
    out = []
    for s, e in recs:
        s_dt = datetime.fromisoformat(s)
        e_dt = datetime.fromisoformat(e) if e else now
        out.append({"start": s, "end": e, "seconds": int((e_dt - s_dt).total_seconds())})
    return out[::-1]


def build_stats():
    db = get_db()
    urls = [r["url"] for r in db.execute("SELECT DISTINCT url FROM checks ORDER BY url")]
    sites = []
    for url in urls:
        rows = db.execute("SELECT * FROM checks WHERE url=? ORDER BY id", (url,)).fetchall()
        total = len(rows)
        up = sum(r["is_up"] for r in rows)
        uptime = round(up / total * 100, 3) if total else 0
        ok_ms = [r["response_ms"] for r in rows if r["is_up"]]
        last = rows[-1]
        sites.append(
            {
                "url": url,
                "is_up": bool(last["is_up"]),
                "status_code": last["status_code"],
                "last_ms": round(last["response_ms"]),
                "avg_ms": round(sum(ok_ms) / len(ok_ms)) if ok_ms else 0,
                "min_ms": round(min(ok_ms)) if ok_ms else 0,
                "max_ms": round(max(ok_ms)) if ok_ms else 0,
                "total": total,
                "failed": total - up,
                "uptime": uptime,
                "sla_met": uptime >= SLA_TARGET,
                "last_check": last["ts"],
                "downtimes": downtime_records(rows)[:10],
                "history": [[r["ts"], round(r["response_ms"]), r["is_up"]] for r in rows[-HISTORY:]],
            }
        )
    return sites


@app.route("/api/stats")
def stats():
    resp = jsonify(
        server_time=datetime.now(timezone.utc).isoformat(), sla=SLA_TARGET, sites=build_stats()
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/export.csv")
def export_csv():
    rows = get_db().execute(
        "SELECT ts, url, status_code, response_ms, is_up FROM checks ORDER BY id"
    ).fetchall()
    lines = ["timestamp,url,status_code,response_ms,is_up"]
    lines += [
        f'{r["ts"]},{r["url"]},{r["status_code"]},{r["response_ms"]},{r["is_up"]}' for r in rows
    ]
    return Response(
        "\n".join(lines),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=availability_checks.csv"},
    )


# ---------------------------------------------------------------- frontend
PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Availability Monitor</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root{--bg:#F2F5F4;--panel:#fff;--ink:#14212B;--mute:#63727D;--line:#E0E7E5;--chip:#E8EEEC;
--up:#1F9D6B;--down:#D6453D;--slow:#E3A008;--accent:#1D4E89;--tint-up:#E3F4EC;--tint-down:#FBE6E4}
:root[data-theme=dark]{--bg:#0E1B2A;--panel:#152739;--ink:#E7EEF3;--mute:#8DA1B1;--line:#233A52;--chip:#1D3249;
--up:#3CC48C;--down:#FF6B61;--slow:#F2B63C;--accent:#6FA8E8;--tint-up:#153A38;--tint-down:#40262C}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 Figtree,system-ui,Segoe UI,Arial,sans-serif;font-variant-numeric:tabular-nums}
button,input,select{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.wrap{max-width:1040px;margin:0 auto;padding:0 18px 60px}
.top{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:18px 0}
.top h1{font-size:18px;margin:0;font-weight:800;letter-spacing:-.01em;margin-right:auto}
.pill{display:inline-flex;align-items:center;gap:7px;background:var(--chip);border-radius:99px;padding:5px 12px;font-weight:600;font-size:13px}
.pill i{width:8px;height:8px;border-radius:50%;background:var(--up);animation:pulse 2s infinite}
.pill.off i{background:var(--mute);animation:none}.pill.err i{background:var(--down);animation:none}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--up) 60%,transparent)}70%{box-shadow:0 0 0 8px transparent}100%{box-shadow:0 0 0 0 transparent}}
.btn{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer;font-weight:600;font-size:13px;text-decoration:none;display:inline-block}
.btn:hover{border-color:var(--accent)}.btn[aria-pressed=true]{background:var(--accent);color:#fff;border-color:var(--accent)}
.banner{border-radius:14px;padding:28px 30px;background:var(--tint-up);border-left:8px solid var(--up);margin-bottom:22px}
.banner.bad{background:var(--tint-down);border-left-color:var(--down)}
.banner.wait{background:var(--chip);border-left-color:var(--mute)}
.banner h2{margin:0;font-size:clamp(26px,4.4vw,40px);font-weight:800;letter-spacing:-.025em;line-height:1.1}
.banner p{margin:6px 0 0;color:var(--mute)}
.figs{display:flex;flex-wrap:wrap;gap:12px 44px;margin-top:22px}
.figs div b{display:block;font-size:24px;font-weight:700}.figs div span{font-size:13px;color:var(--mute)}
.tools{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.tools input,.tools select{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.tools input{flex:1;min-width:180px}
.list{background:var(--panel);border:1px solid var(--line);border-radius:14px;overflow:hidden}
.site+.site{border-top:1px solid var(--line)}
.head{display:grid;grid-template-columns:22px minmax(150px,1.1fr) 2fr 76px 80px 16px;gap:16px;align-items:center;width:100%;background:none;border:0;padding:16px 20px;text-align:left;cursor:pointer}
.head:hover{background:color-mix(in srgb,var(--chip) 45%,transparent)}
.dot{width:14px;height:14px;border-radius:50%;background:var(--up)}.dot.d{background:var(--down)}
.name b{display:block;font-weight:700;word-break:break-all}
.name small,.num small{display:block;color:var(--mute);font-size:12.5px}
.num{text-align:right}.num b{font-weight:700;font-size:16px;display:block}
.strip{display:flex;gap:2px;height:30px}
.strip i{flex:1;border-radius:2px;background:var(--up);min-width:2px}
.strip i.d{background:var(--down)}.strip i.s{background:var(--slow)}.strip i.e{background:var(--line)}
.chev{width:8px;height:8px;border:solid var(--mute);border-width:0 2px 2px 0;transform:rotate(45deg);transition:transform .15s}
.head[aria-expanded=true] .chev{transform:rotate(-135deg)}
.detail{padding:4px 22px 24px 58px}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:14px;margin:6px 0 18px}
.facts b{display:block;font-size:19px}.facts span{font-size:12.5px;color:var(--mute)}
.sla{margin-bottom:20px}.sla p{margin:0 0 6px;font-weight:600}
.bar{position:relative;height:10px;border-radius:6px;background:var(--chip)}
.bar i{position:absolute;inset:0 auto 0 0;border-radius:6px;background:var(--up)}
.bar.bad i{background:var(--down)}.bar u{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--ink)}
.chips{display:flex;gap:6px;margin-bottom:8px;align-items:center}.chips span{color:var(--mute);font-size:13px;margin-right:6px}
.chip{border:0;background:var(--chip);border-radius:99px;padding:3px 12px;cursor:pointer;font-size:13px;font-weight:600}
.chip[aria-pressed=true]{background:var(--accent);color:#fff}
.chart{width:100%;height:auto;display:block}
.chart .gl{stroke:var(--line)}.chart .tx{fill:var(--mute);font-size:10px}
.chart .ln{fill:none;stroke:var(--accent);stroke-width:2;stroke-linejoin:round}
.chart .fl{fill:var(--accent);opacity:.12}.chart .dn{fill:var(--down);opacity:.55}
h3{font-size:14px;margin:20px 0 6px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line)}th{color:var(--mute);font-weight:600;font-size:13px}
.ongoing{color:var(--down);font-weight:700}.muted{color:var(--mute)}
.empty{padding:40px 20px;text-align:center;color:var(--mute)}
#toasts{position:fixed;right:16px;bottom:16px;display:flex;flex-direction:column;gap:8px;z-index:9}
.toast{background:var(--ink);color:var(--bg);border-radius:10px;padding:11px 16px;font-weight:600;border-left:6px solid var(--up);box-shadow:0 6px 20px rgba(0,0,0,.25)}
.toast.d{border-left-color:var(--down)}
@media(max-width:760px){.head{grid-template-columns:22px 1fr auto 16px;gap:10px 12px}.strip{grid-column:1/-1;order:9}.hm{display:none}.detail{padding-left:20px}}
@media(prefers-reduced-motion:reduce){.pill i{animation:none}.chev{transition:none}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <h1>Availability Monitor</h1>
    <span class="pill" id="live"><i></i><span id="livetxt">Connecting</span></span>
    <button class="btn" id="pause" aria-pressed="false">Pause</button>
    <button class="btn" id="snd" aria-pressed="false">Sound alerts</button>
    <button class="btn" id="theme">Theme</button>
    <a class="btn" href="/export.csv">Export CSV</a>
  </div>

  <section class="banner wait" id="banner">
    <h2 id="bh">Waiting for the first check</h2>
    <p id="bp">Start monitor.py on your Ubuntu VM and results will appear here.</p>
    <div class="figs" id="figs"></div>
  </section>

  <div class="tools">
    <input id="q" type="search" placeholder="Filter websites" aria-label="Filter websites">
    <select id="sort" aria-label="Sort websites">
      <option value="status">Down first</option>
      <option value="uptime">Lowest uptime</option>
      <option value="slow">Slowest first</option>
      <option value="name">Name</option>
    </select>
  </div>
  <div class="list" id="list"><div class="empty">No data yet.</div></div>
</div>
<div id="toasts" aria-live="polite"></div>

<script>
const SLA = __SLA__;
const $ = s => document.querySelector(s);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const RANGES = {'15m':9e5,'1h':36e5,'6h':216e5,'All':Infinity};
const SLOW_MS = 1500;
let sites = [], prevUp = {}, open = new Set(), range = '1h', q = '', sortBy = 'status';
let paused = false, sound = false, failing = false, lastOk = 0, skew = 0, audio = null;

const now = () => Date.now() + skew;
const fmtMs = n => n >= 1000 ? (n / 1000).toFixed(2) + ' s' : n + ' ms';
const fmtDur = s => { const h = Math.floor(s/3600), m = Math.floor(s%3600/60), x = s%60; return h ? `${h}h ${m}m` : m ? `${m}m ${x}s` : `${x}s`; };
const fmtTime = t => new Date(t).toLocaleString([], {month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit'});
const ago = t => { const s = Math.max(0, Math.round((now() - new Date(t)) / 1000)); return s < 60 ? s + 's ago' : s < 3600 ? Math.floor(s/60) + 'm ago' : Math.floor(s/3600) + 'h ago'; };
const host = u => u.replace(/^https?:\/\//, '');

function strip(s) {
  const h = s.history.slice(-60);
  return '<div class="strip" aria-hidden="true">' + '<i class="e"></i>'.repeat(60 - h.length) +
    h.map(c => `<i class="${!c[2] ? 'd' : c[1] > SLOW_MS ? 's' : ''}" title="${fmtTime(c[0])}: ${c[2] ? c[1] + ' ms' : 'Down'}"></i>`).join('') + '</div>';
}

function chart(s) {
  const span = RANGES[range], t = now();
  let pts = s.history.map(c => ({t: new Date(c[0]).getTime(), ms: c[1], up: c[2]}));
  if (span !== Infinity) pts = pts.filter(p => p.t >= t - span);
  if (pts.length < 2) return '<p class="muted">Not enough checks in this range yet.</p>';
  const W = 640, H = 170, L = 46, R = 8, T = 10, B = 22;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  const mx = Math.max(100, ...pts.filter(p => p.up).map(p => p.ms)) * 1.15;
  const X = v => L + (v - t0) / ((t1 - t0) || 1) * (W - L - R), Y = v => T + (1 - v / mx) * (H - T - B);
  let line = '', fill = '', seg = [];
  const flush = () => {
    if (!seg.length) return;
    const p = seg.map(q => `${X(q.t).toFixed(1)} ${Y(q.ms).toFixed(1)}`);
    line += 'M' + p.join('L');
    fill += `M${X(seg[0].t).toFixed(1)} ${Y(0)}L` + p.join('L') + `L${X(seg[seg.length-1].t).toFixed(1)} ${Y(0)}Z`;
    seg = [];
  };
  pts.forEach(p => p.up ? seg.push(p) : flush()); flush();
  const downs = pts.filter(p => !p.up).map(p => `<rect class="dn" x="${(X(p.t) - 2).toFixed(1)}" y="${T}" width="4" height="${H - T - B}"><title>${fmtTime(p.t)}: Down</title></rect>`).join('');
  const grid = [0, .5, 1].map(f => `<line class="gl" x1="${L}" x2="${W - R}" y1="${Y(mx * f).toFixed(1)}" y2="${Y(mx * f).toFixed(1)}"/><text class="tx" x="${L - 6}" y="${(Y(mx * f) + 3).toFixed(1)}" text-anchor="end">${Math.round(mx * f)} ms</text>`).join('');
  const tm = v => new Date(v).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Response time chart">${grid}<path class="fl" d="${fill}"/>${downs}<path class="ln" d="${line}"/><text class="tx" x="${L}" y="${H - 6}">${tm(t0)}</text><text class="tx" x="${W - R}" y="${H - 6}" text-anchor="end">${tm(t1)}</text></svg>`;
}

function detail(s) {
  const chips = Object.keys(RANGES).map(r => `<button class="chip" data-r="${r}" aria-pressed="${r === range}">${r}</button>`).join('');
  const rows = s.downtimes.map(d => `<tr><td>${fmtTime(d.start)}</td><td>${d.end ? fmtTime(d.end) : '<span class="ongoing">Still down</span>'}</td><td>${fmtDur(d.seconds)}</td></tr>`).join('');
  return `<div class="detail">
    <div class="facts">
      <div><b>${fmtMs(s.avg_ms)}</b><span>Average response</span></div>
      <div><b>${fmtMs(s.min_ms)}</b><span>Fastest</span></div>
      <div><b>${fmtMs(s.max_ms)}</b><span>Slowest</span></div>
      <div><b>${s.total}</b><span>Checks run</span></div>
      <div><b>${s.failed}</b><span>Checks failed</span></div>
    </div>
    <div class="sla"><p>${s.sla_met ? 'Meets' : 'Below'} the ${SLA}% availability target</p>
      <div class="bar ${s.sla_met ? '' : 'bad'}"><i style="width:${s.uptime}%"></i><u style="left:${SLA}%"></u></div></div>
    <div class="chips"><span>Response time</span>${chips}</div>
    ${chart(s)}
    <h3>Downtime records</h3>
    ${rows ? `<table><tr><th>Went down</th><th>Recovered</th><th>Duration</th></tr>${rows}</table>` : '<p class="muted">No downtime recorded.</p>'}
  </div>`;
}

const sorters = {
  status: (a, b) => (a.is_up - b.is_up) || a.url.localeCompare(b.url),
  uptime: (a, b) => a.uptime - b.uptime,
  slow: (a, b) => b.avg_ms - a.avg_ms,
  name: (a, b) => a.url.localeCompare(b.url),
};

function render() {
  const total = sites.length, down = sites.filter(s => !s.is_up).length;
  const banner = $('#banner');
  if (total) {
    banner.className = 'banner' + (down ? ' bad' : '');
    $('#bh').textContent = down === 0 ? (total === 1 ? 'Your website is up' : `All ${total} websites are up`)
      : down === total ? (total === 1 ? 'Your website is down' : `All ${total} websites are down`)
      : `${down} of ${total} websites are down`;
    $('#bp').textContent = down ? 'Down: ' + sites.filter(s => !s.is_up).map(s => host(s.url)).join(', ') : 'Every check passed on the latest round.';
    const checks = sites.reduce((a, s) => a + s.total, 0), failed = sites.reduce((a, s) => a + s.failed, 0);
    const okSites = sites.filter(s => s.is_up && s.avg_ms);
    const avg = okSites.length ? Math.round(okSites.reduce((a, s) => a + s.avg_ms, 0) / okSites.length) : 0;
    $('#figs').innerHTML =
      `<div><b>${(100 * (checks - failed) / checks).toFixed(2)}%</b><span>Overall uptime</span></div>` +
      `<div><b>${avg ? fmtMs(avg) : 'n/a'}</b><span>Average response</span></div>` +
      `<div><b>${checks}</b><span>Checks run</span></div>` +
      `<div><b>${failed}</b><span>Checks failed</span></div>`;
  }
  const list = sites.filter(s => s.url.toLowerCase().includes(q)).sort(sorters[sortBy]);
  $('#list').innerHTML = list.length ? list.map(s => {
    const o = open.has(s.url);
    return `<article class="site"><button class="head" data-u="${esc(s.url)}" aria-expanded="${o}">
      <span class="dot ${s.is_up ? '' : 'd'}"></span>
      <span class="name"><b>${esc(host(s.url))}</b><small>${s.is_up ? 'HTTP ' + s.status_code : 'Unreachable'}</small><small>Checked ${ago(s.last_check)}</small></span>
      ${strip(s)}
      <span class="num"><b>${s.uptime}%</b><small>Uptime</small></span>
      <span class="num hm"><b>${s.is_up ? fmtMs(s.last_ms) : 'n/a'}</b><small>Latest</small></span>
      <span class="chev"></span></button>${o ? detail(s) : ''}</article>`;
  }).join('') : `<div class="empty">${total ? 'No websites match your filter.' : 'No data yet. Start monitor.py on the VM.'}</div>`;
}

function setLive() {
  const el = $('#live'), t = $('#livetxt');
  if (paused) { el.className = 'pill off'; t.textContent = 'Paused'; }
  else if (failing) { el.className = 'pill err'; t.textContent = 'Connection lost, retrying'; }
  else if (lastOk) { el.className = 'pill'; t.textContent = 'Live, updated ' + Math.round((Date.now() - lastOk) / 1000) + 's ago'; }
}

function toast(msg, cls) {
  const d = document.createElement('div');
  d.className = 'toast ' + cls; d.textContent = msg;
  $('#toasts').appendChild(d);
  setTimeout(() => d.remove(), 7000);
}

function beep(up) {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    const o = audio.createOscillator(), g = audio.createGain();
    o.frequency.value = up ? 880 : 330; g.gain.value = .08;
    o.connect(g); g.connect(audio.destination); o.start(); o.stop(audio.currentTime + .25);
  } catch (e) {}
}

function detectChanges(next) {
  next.forEach(s => {
    const was = prevUp[s.url];
    if (was !== undefined && was !== s.is_up) {
      toast(host(s.url) + (s.is_up ? ' is back up' : ' is down'), s.is_up ? '' : 'd');
      if (sound) beep(s.is_up);
    }
    prevUp[s.url] = s.is_up;
  });
  const n = next.filter(s => !s.is_up).length;
  document.title = (n ? `(${n} down) ` : '') + 'Availability Monitor';
}

async function poll() {
  if (paused) return;
  try {
    const r = await fetch('/api/stats', {cache: 'no-store'});
    if (!r.ok) throw new Error(r.status);
    const j = await r.json();
    skew = Date.parse(j.server_time) - Date.now();
    detectChanges(j.sites);
    sites = j.sites; lastOk = Date.now(); failing = false;
    render();
  } catch (e) { failing = true; }
  setLive();
}

$('#list').addEventListener('click', e => {
  const c = e.target.closest('.chip');
  if (c) { range = c.dataset.r; render(); return; }
  const h = e.target.closest('.head');
  if (h) { const u = h.dataset.u; open.has(u) ? open.delete(u) : open.add(u); render(); }
});
$('#q').addEventListener('input', e => { q = e.target.value.trim().toLowerCase(); render(); });
$('#sort').addEventListener('change', e => { sortBy = e.target.value; render(); });
$('#pause').addEventListener('click', e => {
  paused = !paused; e.target.setAttribute('aria-pressed', paused); e.target.textContent = paused ? 'Resume' : 'Pause';
  setLive(); if (!paused) poll();
});
$('#snd').addEventListener('click', e => {
  sound = !sound; e.target.setAttribute('aria-pressed', sound); if (sound) beep(true);
});
$('#theme').addEventListener('click', () => {
  const dark = document.documentElement.dataset.theme !== 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  try { localStorage.setItem('theme', dark ? 'dark' : 'light'); } catch (e) {}
});
(() => {
  let t = null;
  try { t = localStorage.getItem('theme'); } catch (e) {}
  if (!t && window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches) t = 'dark';
  if (t) document.documentElement.dataset.theme = t;
})();

setInterval(poll, 5000);
setInterval(setLive, 1000);
poll();
</script>
</body>
</html>
"""


@app.route("/")
def dashboard():
    return Response(PAGE.replace("__SLA__", str(SLA_TARGET)), mimetype="text/html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
