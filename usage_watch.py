#!/usr/bin/env python3
"""
Temporary usage-object watcher for a single Claude Code transcript.

Reads only. Never writes to ~/.claude. No hooks, no settings changes.
Kill it and every trace is gone.

    python3 usage_watch.py <transcript.jsonl> [port]
"""

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

TARGET = os.path.expanduser(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8787
# session ids never to follow in auto mode (e.g. the window running this tool)
EXCLUDE = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else set()
PROJECTS = os.path.expanduser("~/.claude/projects")


def active_transcript():
    """In auto mode, the most recently written transcript that isn't excluded."""
    if TARGET != "auto":
        return TARGET
    best, best_mtime = None, -1.0
    for root, _dirs, files in os.walk(PROJECTS):
        if os.path.basename(root) == "subagents":
            continue
        for name in files:
            if not name.endswith(".jsonl"):
                continue
            if any(x and x in name for x in EXCLUDE):
                continue
            path = os.path.join(root, name)
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if mtime > best_mtime:
                best, best_mtime = path, mtime
    return best

# Opus 5 list rates, $/token
BASE_IN = 5.0 / 1_000_000
BASE_OUT = 25.0 / 1_000_000
MULT = {"fresh": 1.0, "read": 0.1, "write_1h": 2.0, "write_5m": 1.25}


def turn_cost(u):
    cc = u.get("cache_creation") or {}
    h1 = cc.get("ephemeral_1h_input_tokens", 0)
    m5 = cc.get("ephemeral_5m_input_tokens", 0)
    if not (h1 or m5):  # older records lack the nested split
        h1 = u.get("cache_creation_input_tokens", 0)
    return (
        u.get("input_tokens", 0) * MULT["fresh"]
        + u.get("cache_read_input_tokens", 0) * MULT["read"]
        + h1 * MULT["write_1h"]
        + m5 * MULT["write_5m"]
    ) * BASE_IN + u.get("output_tokens", 0) * BASE_OUT


def read_turns(path):
    """Every assistant record's usage object, deduped by message id, in order."""
    turns, seen = [], set()
    if not path:
        return []
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("type") != "assistant":
                    continue
                msg = rec.get("message") or {}
                usage, mid = msg.get("usage"), msg.get("id")
                if not usage or not mid or mid in seen:
                    continue
                seen.add(mid)
                cc = usage.get("cache_creation") or {}
                turns.append(
                    {
                        "n": len(turns) + 1,
                        "id": mid,
                        "model": msg.get("model"),
                        "ts": rec.get("timestamp"),
                        "usage": usage,
                        "input_tokens": usage.get("input_tokens", 0),
                        "cache_creation_input_tokens": usage.get(
                            "cache_creation_input_tokens", 0
                        ),
                        "cache_read_input_tokens": usage.get(
                            "cache_read_input_tokens", 0
                        ),
                        "output_tokens": usage.get("output_tokens", 0),
                        "ttl_1h": cc.get("ephemeral_1h_input_tokens", 0),
                        "ttl_5m": cc.get("ephemeral_5m_input_tokens", 0),
                        "cost": round(turn_cost(usage), 6),
                    }
                )
    except FileNotFoundError:
        return []
    return turns


PAGE = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>usage watch</title>
<style>
:root{--bg:#faf9f7;--fg:#1c1b19;--dim:#6b675f;--line:#e3e0d8;--card:#fff;
--fresh:#c2703d;--write:#b5453b;--read:#4a7c6f;--out:#5b6ba8}
@media(prefers-color-scheme:dark){:root{--bg:#16150f;--fg:#eeece6;--dim:#8f8a80;
--line:#2e2c25;--card:#1e1d16}}
*{box-sizing:border-box}
body{margin:0;padding:24px;background:var(--bg);color:var(--fg);
font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
header{display:flex;flex-wrap:wrap;gap:16px;align-items:baseline;
border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:20px}
h1{font-size:15px;margin:0;font-weight:600;letter-spacing:.02em}
.meta{color:var(--dim);font-size:12px}
.live{color:var(--read);font-size:12px}
.live.stale{color:var(--dim)}
.totals{display:flex;gap:20px;flex-wrap:wrap;margin-left:auto;font-size:12px}
.totals b{font-weight:600}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:14px 16px;margin-bottom:12px}
.card.new{animation:pop .7s ease}
@keyframes pop{from{border-color:var(--fresh);transform:translateY(-4px)}to{}}
.hdr{display:flex;gap:12px;align-items:baseline;margin-bottom:10px}
.turn{font-weight:600}
.hdr .meta{margin-left:auto}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.f{border-left:3px solid var(--line);padding-left:9px}
.f .k{font-size:10.5px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em}
.f .v{font-size:19px;font-weight:600;font-variant-numeric:tabular-nums}
.f .d{font-size:11px;color:var(--dim)}
.f.fresh{border-color:var(--fresh)} .f.write{border-color:var(--write)}
.f.read{border-color:var(--read)}  .f.out{border-color:var(--out)}
.bar{display:flex;height:5px;border-radius:3px;overflow:hidden;margin-top:11px;
background:var(--line)}
.bar i{display:block}
.foot{display:flex;gap:14px;margin-top:9px;font-size:11.5px;color:var(--dim);
flex-wrap:wrap}
details{margin-top:9px}
summary{cursor:pointer;font-size:11.5px;color:var(--dim)}
pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;
padding:10px;overflow-x:auto;font-size:11.5px;margin:7px 0 0}
.empty{color:var(--dim);padding:40px 0;text-align:center}
</style></head><body>
<header>
  <h1>usage watch</h1>
  <span class="meta" id="file"></span>
  <span class="live" id="live">connecting</span>
  <div class="totals" id="totals"></div>
</header>
<div id="cards"><div class="empty">waiting for first assistant turn…</div></div>
<script>
const N = n => n.toLocaleString();
const money = c => '$' + (c < 0.01 ? c.toFixed(4) : c.toFixed(3));
let known = new Set(), first = true;

function field(cls, key, val, sub) {
  return `<div class="f ${cls}"><div class="k">${key}</div>
    <div class="v">${N(val)}</div><div class="d">${sub || '&nbsp;'}</div></div>`;
}

function card(t, prev, isNew) {
  const totalIn = t.input_tokens + t.cache_creation_input_tokens + t.cache_read_input_tokens;
  const pct = v => totalIn ? (v / totalIn * 100).toFixed(2) + '%' : '0%';
  const delta = (a, b) => {
    if (!prev) return '';
    const d = a - b;
    return d === 0 ? '±0' : (d > 0 ? '+' : '') + N(d);
  };
  const ttl = t.ttl_1h ? '1h TTL ×2.0' : (t.ttl_5m ? '5m TTL ×1.25' : '');
  const time = t.ts ? new Date(t.ts).toLocaleTimeString() : '';
  return `<div class="card${isNew ? ' new' : ''}">
    <div class="hdr"><span class="turn">turn ${t.n}</span>
      <span class="meta">${t.model || ''}</span>
      <span class="meta">${time}</span></div>
    <div class="grid">
      ${field('fresh', 'input_tokens', t.input_tokens, '×1.0 · ' + pct(t.input_tokens))}
      ${field('write', 'cache_creation', t.cache_creation_input_tokens, ttl + ' · ' + delta(t.cache_creation_input_tokens, prev && prev.cache_creation_input_tokens))}
      ${field('read', 'cache_read', t.cache_read_input_tokens, '×0.1 · ' + delta(t.cache_read_input_tokens, prev && prev.cache_read_input_tokens))}
      ${field('out', 'output_tokens', t.output_tokens, '×5.0 vs input')}
    </div>
    <div class="bar">
      <i style="width:${pct(t.cache_read_input_tokens)};background:var(--read)"></i>
      <i style="width:${pct(t.cache_creation_input_tokens)};background:var(--write)"></i>
      <i style="width:${pct(t.input_tokens)};background:var(--fresh)"></i>
    </div>
    <div class="foot">
      <span>prompt <b>${N(totalIn)}</b></span>
      <span>cost <b>${money(t.cost)}</b></span>
      <span>${t.id}</span>
    </div>
    <details><summary>raw usage object</summary>
      <pre>${JSON.stringify(t.usage, null, 2)}</pre></details>
  </div>`;
}

async function tick() {
  let d;
  try {
    d = await (await fetch('/api/usage')).json();
    document.getElementById('live').textContent = '● live';
    document.getElementById('live').className = 'live';
  } catch (e) {
    document.getElementById('live').textContent = '○ server down';
    document.getElementById('live').className = 'live stale';
    return;
  }
  document.getElementById('file').textContent = (d.cwd ? d.cwd + '  ·  ' : '') + d.file;
  const T = d.turns;
  if (!T.length) return;

  const sum = k => T.reduce((a, t) => a + t[k], 0);
  document.getElementById('totals').innerHTML =
    `<span>turns <b>${T.length}</b></span>
     <span>read <b>${N(sum('cache_read_input_tokens'))}</b></span>
     <span>written <b>${N(sum('cache_creation_input_tokens'))}</b></span>
     <span>out <b>${N(sum('output_tokens'))}</b></span>
     <span>session <b>${money(T.reduce((a, t) => a + t.cost, 0))}</b></span>`;

  // newest first
  const html = T.map((t, i) => card(t, T[i - 1], !first && !known.has(t.id)))
                .reverse().join('');
  document.getElementById('cards').innerHTML = html;
  T.forEach(t => known.add(t.id));
  first = false;
}
tick();
setInterval(tick, 1500);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body, ctype):
        raw = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/api/usage"):
            path = active_transcript()
            payload = {
                "file": os.path.basename(path) if path else "(no transcript)",
                "cwd": os.path.basename(os.path.dirname(path)) if path else "",
                "turns": read_turns(path),
                "now": time.time(),
            }
            self._send(json.dumps(payload), "application/json")
        elif self.path in ("/", "/index.html"):
            self._send(PAGE, "text/html; charset=utf-8")
        else:
            self.send_error(404)

    def log_message(self, *a):
        pass  # quiet


if __name__ == "__main__":
    if TARGET != "auto" and not os.path.exists(TARGET):
        sys.exit("no such transcript: " + TARGET)
    if TARGET == "auto":
        print(f"auto-following newest transcript (excluding: {','.join(EXCLUDE) or 'none'})", flush=True)
        print(f"currently: {active_transcript()}", flush=True)
    else:
        print(f"watching {TARGET}", flush=True)
    print(f"http://127.0.0.1:{PORT}", flush=True)
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
