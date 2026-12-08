#!/usr/bin/env python3
"""Serve a local page for a hard choice: options, assumptions and evidence side by side.

    python3 page.py SPEC.json [--port N]

SPEC.json (all keys but "title" and "options" are optional):

    {"title": "...", "question": "...",
     "options": [{"name": "...", "summary": "...", "for": ["..."], "against": ["..."],
                  "assumes": ["..."], "evidence": ["..."]}],
     "assumptions": [{"text": "...", "check": "cheapest check"}]}

Plain HTML on 0.0.0.0, the first free port in 10000-10100 (never a hosted chat page). The page
shows a copy-back block of the user's choices (the chosen option, why the others fall,
each assumption's confidence and what would change their mind). "Save" writes it to
SPEC.answers.md next to the spec, which Qwen reads; "Copy" puts it on the clipboard
to paste into the chat. Stop the server with Ctrl-C or by killing it.
"""
import argparse
import json
import os
import secrets
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PORTS = range(10000, 10101)
MAX_ANSWER = 100_000

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Think first</title>
<style>
:root{color-scheme:light dark;--b:#8884;--bg2:#8881;--ac:#2a6fdb}
body{font:15px/1.45 system-ui,sans-serif;max-width:1200px;margin:0 auto;padding:1rem}
h1{font-size:1.4rem;margin:.2rem 0}h2{font-size:1.05rem;margin:1.4rem 0 .4rem}
.q{opacity:.8;margin:0 0 1rem}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:.8rem;align-items:start}
.card{border:1px solid var(--b);border-radius:8px;padding:.7rem .9rem;background:var(--bg2)}
.card.pick{border-color:var(--ac);box-shadow:0 0 0 2px var(--ac)}
.card h3{margin:0 0 .3rem;font-size:1rem}
.card h4{margin:.6rem 0 .1rem;font-size:.75rem;text-transform:uppercase;letter-spacing:.04em;opacity:.7}
.card ul{margin:0;padding-left:1.1rem}
label{display:block;margin-top:.5rem}
textarea,input[type=text]{width:100%;box-sizing:border-box;font:inherit;padding:.3rem}
.as{border:1px solid var(--b);border-radius:8px;padding:.6rem .9rem;margin:.5rem 0}
.as .check{opacity:.75;font-size:.9em}
output{font-variant-numeric:tabular-nums;display:inline-block;min-width:3ch}
pre{white-space:pre-wrap;border:1px solid var(--b);border-radius:8px;padding:.8rem;background:var(--bg2)}
button{font:inherit;padding:.4rem .9rem;margin-right:.4rem}
</style>
<h1 id="title"></h1><p class="q" id="question"></p>
<h2>Options</h2><div class="cols" id="options"></div>
<div id="aswrap"><h2>Assumptions</h2><div id="assumptions"></div></div>
<h2>Anything else</h2><textarea id="notes" rows="3" placeholder="What you know that none of this says"></textarea>
<h2>Your choices (what Qwen reads)</h2>
<pre id="out"></pre>
<button id="copy">Copy</button><button id="save">Save for Qwen</button><span id="msg"></span>
<script>
const SPEC = __SPEC__;
const TOKEN = __TOKEN__;
const $ = id => document.getElementById(id);
const state = {pick: null, why: {}, conf: {}, mind: {}};
function el(tag, text, cls){const e=document.createElement(tag); if(text!==undefined)e.textContent=text; if(cls)e.className=cls; return e;}
function list(card, head, items){
  if(!items||!items.length) return;
  card.append(el('h4', head)); const ul=el('ul'); items.forEach(i=>ul.append(el('li', i))); card.append(ul);
}
$('title').textContent = SPEC.title; document.title = SPEC.title;
$('question').textContent = SPEC.question || '';
SPEC.options.forEach((o, i) => {
  const card = el('div', undefined, 'card');
  const pick = el('label'); const r = el('input'); r.type='radio'; r.name='pick';
  r.onchange = () => {state.pick = i; render();};
  pick.append(r, ' Choose this one'); card.append(el('h3', o.name), pick);
  if (o.summary) card.append(el('p', o.summary));
  list(card, 'For', o.for); list(card, 'Against', o.against);
  list(card, 'Assumes', o.assumes); list(card, 'Evidence', o.evidence);
  const w = el('label', 'Why not this one, if you reject it'); const t = el('input'); t.type='text';
  t.oninput = () => {state.why[i] = t.value; render();}; w.append(t); card.append(w);
  card.dataset.i = i; $('options').append(card);
});
if (!(SPEC.assumptions||[]).length) $('aswrap').hidden = true;
(SPEC.assumptions||[]).forEach((a, i) => {
  const box = el('div', undefined, 'as'); box.append(el('div', a.text));
  if (a.check) box.append(el('div', 'Cheapest check: ' + a.check, 'check'));
  const l = el('label', 'How sure are you? '); const s = el('input'); s.type='range'; s.min=0; s.max=100; s.step=5; s.value=50;
  const o = el('output', 'not set'); state.conf[i] = null;
  s.oninput = () => {state.conf[i] = +s.value; o.textContent = s.value + '%'; render();}; l.append(s, ' ', o);
  const m = el('label', 'What would change your mind?'); const t = el('input'); t.type='text';
  t.oninput = () => {state.mind[i] = t.value; render();}; m.append(t); box.append(l, m); $('assumptions').append(box);
});
$('notes').oninput = render;
function text(){
  const L = ['# ' + SPEC.title, ''];
  L.push('Chosen: ' + (state.pick===null ? '(nothing yet)' : SPEC.options[state.pick].name));
  SPEC.options.forEach((o, i) => { if (i!==state.pick && (state.why[i] || state.pick!==null)) L.push('Rejected ' + o.name + ': ' + (state.why[i] || '(no reason given)')); });
  const as = SPEC.assumptions || [];
  if (as.length) L.push('', 'Assumptions:');
  as.forEach((a, i) => L.push('- ' + a.text + ' (sure: ' + (state.conf[i]===null ? 'not set' : state.conf[i] + '%') + (state.mind[i] ? '; would change my mind: ' + state.mind[i] : '') + ')'));
  if ($('notes').value.trim()) L.push('', 'Also: ' + $('notes').value.trim());
  return L.join('\\n');
}
function render(){
  document.querySelectorAll('.card').forEach(c => c.classList.toggle('pick', +c.dataset.i === state.pick));
  $('out').textContent = text();
}
$('copy').onclick = async () => {
  try {await navigator.clipboard.writeText(text()); $('msg').textContent = 'Copied';}
  catch (e) {const r = document.createRange(); r.selectNodeContents($('out')); getSelection().removeAllRanges(); getSelection().addRange(r); $('msg').textContent = 'Selected: press Ctrl+C';}
};
$('save').onclick = async () => {
  try {
    const r = await fetch('/answer?t=' + TOKEN, {method:'POST', body:text()});
    $('msg').textContent = r.ok ? 'Saved: tell Qwen' : 'Save failed';
  } catch (e) {$('msg').textContent = 'Save failed: is the server still running?';}
};
render();
</script>
</html>
"""


def render(spec, token=""):
    """The page for a spec; no `<` of the JSON survives, so it can't touch the script tag."""
    data = json.dumps(spec).replace("<", "\\u003c")
    return PAGE.replace("__TOKEN__", json.dumps(token)).replace("__SPEC__", data)


def check(spec, name):
    """Refuse a spec the page can't show, rather than serve a blank page."""
    options = spec.get("options")
    if not isinstance(spec.get("title"), str) or not isinstance(options, list) or not options:
        raise SystemExit(f"{name}: needs a 'title' and a non-empty 'options' list")
    for o in options:
        if not isinstance(o, dict) or not isinstance(o.get("name"), str):
            raise SystemExit(f"{name}: every option needs a 'name'")
        for key in ("for", "against", "assumes", "evidence"):
            if not isinstance(o.get(key, []), list):
                raise SystemExit(f"{name}: option '{o['name']}': '{key}' must be a list")
    if not isinstance(spec.get("assumptions", []), list) or not all(
        isinstance(a, dict) and isinstance(a.get("text"), str) for a in spec.get("assumptions", [])
    ):
        raise SystemExit(f"{name}: 'assumptions' must be a list of {{text, check}}")


def make_server(spec_path, port=None, host="0.0.0.0"):
    spec_path = Path(spec_path)
    spec = json.loads(spec_path.read_text())
    check(spec, spec_path)
    token = secrets.token_urlsafe(16)
    page = render(spec, token).encode()
    answers = spec_path.with_suffix(".answers.md")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = page if self.path in ("/", "/index.html") else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            url = urlparse(self.path)
            given = parse_qs(url.query).get("t", [""])[0]
            size = self.headers.get("Content-Length", "")
            if url.path != "/answer" or not secrets.compare_digest(given.encode(), token.encode()):
                status = 404 if url.path != "/answer" else 403
            elif not size.isdecimal() or not 0 < int(size) <= MAX_ANSWER:
                status = 400
            else:
                answers.write_text(self.rfile.read(int(size)).decode("utf-8", "replace") + "\n")
                status = 204
            self.send_response(status)
            self.end_headers()

        def log_message(self, *args):
            pass

    for p in [port] if port else PORTS:
        try:
            return ThreadingHTTPServer((host, p), Handler), answers
        except OSError:
            if port:
                raise
    raise SystemExit("no free port in 10000-10100")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("spec")
    ap.add_argument("--port", type=int)
    args = ap.parse_args(argv)
    server, answers = make_server(args.spec, args.port)
    port = server.server_address[1]
    print(f"http://localhost:{port}/  or  http://{socket.gethostname()}:{port}/  "
          f"(answers go to {answers}; stop with: kill {os.getpid()})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
