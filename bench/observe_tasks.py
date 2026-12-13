#!/usr/bin/env python3
"""Observation benchmark: can a scripted agent find and act on the target using only what Umbra returns?

Each task is a localhost page for a UI shape that real agents met (MiniWoB failures and common app
patterns). A solver may use only umbra's printed replies (snapshot, observe, action replies): it never
evals and never writes CSS selectors. The page itself reports success to the fixture server, so a
pass is judged by the page, not by the solver. No model calls, no real sites; every run uses a
throwaway profile.

    UMBRA=path/to/umbra python3 bench/observe_tasks.py [--label base] [--tasks a,b] [--oracle] [--out DIR]

--oracle drives the same pages with CSS selectors, to prove each page can be solved at all.
Results go to DIR/results-LABEL.json; a Markdown table beside them covers every results-*.json.
"""
import argparse
import json
import platform
import re
import subprocess
import sys
import time
from collections import namedtuple
from datetime import date
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tests'))
import test_umbra as base  # throwaway profiles, cleanup on exit
from server import Server

OUT = ROOT / 'docs/evaluation/observation-tasks'
MAX_CALLS = 40
TEXT_FALLBACK = False

Task = namedtuple('Task', 'name family page solve oracle')


class Stuck(Exception):
    """The observation did not show the solver what to act on."""


class Line:
    def __init__(self, raw):
        self.raw = raw
        ref = re.search(r'\[ref=([^\]\s]+)\]', raw)
        self.ref = ref.group(1) if ref else None
        name = re.search(r'"([^"]*)"', raw)
        self.name = name.group(1) if name else (raw.split(': ', 1)[1].strip() if ': ' in raw else '')
        self.role = (re.match(r'\s*- ([\w-]+)', raw) or [None, ''])[1]


def lines(text):
    return [Line(r) for r in text.splitlines()]


def refs(text, pattern, role=None):
    """Controls whose name or line matches pattern, in page order."""
    return [l for l in lines(text) if l.ref and re.search(pattern, l.raw, re.I) and (not role or re.search(role, l.role))]


def in_row(text, anchor, others, pattern):
    """The first control matching pattern between the line showing anchor and the next row's anchor."""
    ls = lines(text)
    start = next((i for i, l in enumerate(ls) if re.search(anchor, l.raw, re.I)), None)
    if start is None:
        raise Stuck(f'row {anchor!r} not in the observation')
    end = next((i for i in range(start + 1, len(ls)) if re.search(others, ls[i].raw, re.I)), len(ls))
    inside = [l for l in ls[start:end] if l.ref]
    for l in inside:
        if re.search(pattern, l.raw, re.I):
            return l
    unnamed = sum(1 for l in inside if not l.name)
    raise Stuck(f'no control matching /{pattern}/ in row {anchor!r}: {len(inside)} controls, {unnamed} without a name')


def one(text, pattern, role=None):
    found = refs(text, pattern, role)
    if not found and TEXT_FALLBACK:  # an agent's usual second try: target the visible text it can read
        for l in lines(text):
            if not l.ref and l.role == 'text' and re.search(pattern, l.raw, re.I):
                l.ref = f'text={l.name}'
                return l
    if not found:
        raise Stuck(f'nothing matching /{pattern}/ with a ref in the observation')
    return found[0]


class Agent:
    """What the solver can do: run umbra commands and read what they print."""

    def __init__(self, profile, url):
        self.profile, self.url = profile, url
        self.calls = self.bytes = 0
        self.ms = 0.0
        self.errors = []

    def do(self, *args):
        if self.calls >= MAX_CALLS:
            raise Stuck(f'gave up after {MAX_CALLS} calls')
        r = base.umbra(*map(str, args), profile=self.profile, timeout=45)
        self.calls += 1
        self.ms += r.elapsed * 1000
        self.bytes += len(r.out) + len(r.err.encode())
        if r.code:
            self.errors.append(f'{args[0]} exit {r.code}: {r.err.strip()[:120]}')
        return r.text + r.err

    def snapshot(self):
        return self.do('snapshot')

    def see(self, reply):
        """The reply if it already shows the page, else one snapshot, as an agent would."""
        return reply if '[ref=' in reply else self.snapshot()


# Pages. @T@ is the task name; hit('done') and hit('wrong') report to the fixture server.
HIT = "const hit=p=>fetch('/'+p+'?task=@T@');"
STYLE = '<style>body{font:15px sans-serif;margin:20px}</style>'

INBOX = STYLE + """<style>.email{display:flex;gap:12px;padding:8px;border-bottom:1px solid #ccc;align-items:center}
.email b{width:80px}.email i{flex:1;font-style:normal}.ic{width:18px;height:18px;border-radius:4px;display:inline-block;cursor:pointer}
.trash{background:#c33}.star{background:#ca3}.starred{background:#fc0}</style><div id=list></div><script>""" + HIT + """
for (const [n, s] of [['Mady', 'Quarterly plan'], ['Alex', 'Lunch?'], ['Priya', 'Invoice 114']]) {
  const r = document.createElement('div'); r.className = 'email';
  r.innerHTML = '<b>' + n + '</b><i>' + s + '</i><span class="ic star"></span><span class="ic trash"></span>';
  r.querySelector('.trash').addEventListener('click', () => { if ('@MODE@' == 'delete' && n == '@WHO@') { r.remove(); hit('done') } else hit('wrong') });
  r.querySelector('.star').addEventListener('click', e => { if ('@MODE@' == 'star' && n == '@WHO@') { e.target.classList.add('starred'); hit('done') } else hit('wrong') });
  list.append(r);
}</script>"""

MENU = STYLE + """<style>#sub{display:none;position:absolute}.top,.it{cursor:pointer;padding:8px;background:#eee}.it{background:#fff;border:1px solid #ccc}</style>
<div class=top id=m>Products</div><div id=sub><div class=it>Laptops</div><div class=it>Phones</div><div class=it>Tablets</div></div><script>""" + HIT + """
m.addEventListener('mouseover', () => setTimeout(() => sub.style.display = 'block', 350));
sub.querySelectorAll('.it').forEach(e => e.addEventListener('click', () => hit(e.textContent == 'Phones' ? 'done' : 'wrong')));</script>"""

CALENDAR = STYLE + """<style>td{border:1px solid #bbb;width:36px;height:30px;text-align:center}</style><h1>Pick a date: December 2026</h1>
<table id=cal></table><script>""" + HIT + """
for (let w = 0, d = 1; d <= 31; w++) { const tr = cal.insertRow(); for (let c = 0; c < 7 && d <= 31; c++, d++) { const td = tr.insertCell(), n = d; td.textContent = n; td.addEventListener('click', () => hit(n == 17 ? 'done' : 'wrong')) } }</script>"""

EDITOR = STYLE + """<style>.tbi{width:22px;height:22px;display:inline-block;background:#468;margin-right:4px;cursor:pointer}
#ed{border:1px solid #888;padding:10px;min-height:60px;margin-top:8px}</style>
<div><span class="tbi bold"></span><span class="tbi italic"></span><span class="tbi underline"></span></div>
<div id=ed contenteditable role=textbox aria-label="Message body">Hello world</div><script>""" + HIT + """
for (const [c, cmd] of [['bold', 'bold'], ['italic', 'italic'], ['underline', 'underline']]) {
  const b = document.querySelector('.' + c);
  b.addEventListener('mousedown', e => e.preventDefault());
  b.addEventListener('click', () => { document.execCommand(cmd); hit(cmd == 'bold' && /<b>|font-weight/.test(ed.innerHTML) ? 'done' : 'wrong') });
}</script>"""

DRAG = STYLE + """<div id=card style="cursor:grab;width:90px;padding:10px;background:#c55;color:#fff">Red cube</div>
<div id=zone style="margin-top:150px;width:200px;height:70px;border:2px dashed #888">Drop zone</div>
<div id=other style="margin-top:20px;width:200px;height:70px;border:2px dashed #888">Archive</div><script>""" + HIT + """
let down = false, y0 = 0;
card.addEventListener('mousedown', e => { down = true; y0 = e.clientY });
addEventListener('mouseup', e => { if (!down) return; down = false; if (Math.abs(e.clientY - y0) < 20) return;
  const r = zone.getBoundingClientRect(); hit(e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom ? 'done' : 'wrong') });</script>"""

TOOLBAR = STYLE + """<style>.tb{width:34px;height:34px;margin-right:6px;cursor:pointer}</style>
<svg width=0 height=0><symbol id=i-a viewBox="0 0 16 16"><rect width=16 height=16 /></symbol><symbol id=i-b viewBox="0 0 16 16"><circle cx=8 cy=8 r=8 /></symbol></svg>
<div id=bar></div><script>""" + HIT + """
for (const n of ['print', 'download', 'share', 'trash']) { const b = document.createElement('button');
  b.className = 'tb ico-' + n; b.innerHTML = '<svg width=16 height=16><use href="#i-' + (n == 'download' ? 'a' : 'b') + '"/></svg>';
  b.addEventListener('click', () => hit(n == 'download' ? 'done' : 'wrong')); bar.append(b) }</script>"""

LISTENER = STYLE + """<style>.card{border:1px solid #aaa;padding:14px;width:300px}.btn{display:inline-block;padding:6px 12px;border:1px solid #468;border-radius:6px;margin:6px 6px 0 0}</style>
<div class=card><h3>Draft invoice</h3><div class=btn id=save>Save draft</div><div class=btn id=drop>Discard</div></div><script>""" + HIT + """
save.addEventListener('click', () => hit('done')); drop.addEventListener('click', () => hit('wrong'));</script>"""

VIRTUAL = STYLE + """<div id=vp style="height:300px;width:320px;overflow:auto;border:1px solid #888"><div id=sp style="height:6000px;position:relative"></div></div><script>""" + HIT + """
function draw() { const f = Math.floor(vp.scrollTop / 30); sp.innerHTML = '';
  for (let i = f; i < Math.min(200, f + 12); i++) { const r = document.createElement('div');
    r.style.cssText = 'position:absolute;left:0;right:0;height:30px;top:' + i * 30 + 'px';
    r.innerHTML = '<span>Order #' + String(i).padStart(4, '0') + '</span> <button>Open</button>';
    r.querySelector('button').addEventListener('click', () => hit(i == 150 ? 'done' : 'wrong')); sp.append(r) } }
vp.addEventListener('scroll', draw); draw();</script>"""

SHADOW = STYLE + """<x-card></x-card><script>""" + HIT + """
customElements.define('x-card', class extends HTMLElement { constructor() { super(); const s = this.attachShadow({mode: 'open'});
  s.innerHTML = '<p>Newsletter</p><button id=a>Subscribe</button> <button id=b>Cancel</button>';
  s.getElementById('a').addEventListener('click', () => hit('done')); s.getElementById('b').addEventListener('click', () => hit('wrong')) } })</script>"""

IFRAME = STYLE + '<h1>Contact us</h1><iframe src="/frame-form?task=@T@" width=420 height=160></iframe>'
FRAME_FORM = STYLE + """<label>Email <input id=e></label> <button id=s>Send</button><script>""" + HIT + """
s.addEventListener('click', () => hit(e.value == 'agent@example.com' ? 'done' : 'wrong'))</script>"""

CONSENT = STYLE + """<h1>Shop</h1><button id=go>Continue</button>
<div id=ov style="position:fixed;inset:0;background:#000a;display:flex;align-items:center;justify-content:center"><div style="background:#fff;padding:20px">
<p>We use cookies.</p><button id=acc>Accept all</button> <button id=man>Manage options</button></div></div><script>""" + HIT + """
acc.addEventListener('click', () => ov.remove()); go.addEventListener('click', () => hit(document.getElementById('ov') ? 'wrong' : 'done'));</script>"""


def inbox(mode, who):
    return INBOX.replace('@MODE@', mode).replace('@WHO@', who)


def solve_inbox(mode, who, others, pattern):
    def solve(a):
        a.do('open', a.url)
        a.do('click', in_row(a.snapshot(), who, others, pattern).ref)
    return solve


def solve_menu(a):
    a.do('open', a.url)
    top = one(a.snapshot(), 'Products')
    seen = a.see(a.do('hover', top.ref))
    a.do('click', one(seen, 'Phones').ref)


def solve_calendar(a):
    a.do('open', a.url)
    a.do('click', one(a.snapshot(), r'"?17"?\s*(\[|$)').ref)


def solve_editor(a):
    a.do('open', a.url)
    text = a.snapshot()
    a.do('click', one(text, 'Message body|Hello', 'textbox|clickable|generic').ref)
    a.do('press', 'Meta+a')
    a.do('click', one(text, 'bold').ref)


def solve_drag(a):
    a.do('open', a.url)
    text = a.snapshot()
    if not re.search('Drop zone', text):
        raise Stuck('drop target not in the observation')
    a.do('drag', one(text, 'Red cube').ref, 'text=Drop zone')


def solve_toolbar(a):
    a.do('open', a.url)
    a.do('click', one(a.snapshot(), 'download').ref)


def solve_button(name):
    def solve(a):
        a.do('open', a.url)
        a.do('click', one(a.snapshot(), name, 'button|clickable|link').ref)
    return solve


def solve_virtual(a):
    a.do('open', a.url)
    text = a.snapshot()
    for _ in range(25):
        if re.search(r'#0150', text):
            a.do('click', in_row(text, '#0150', r'#0151', 'Open').ref)
            return
        anchor = one(text, 'Open')
        a.do('scroll', '--target', anchor.ref, '--dy', 270)
        text = a.snapshot()
    raise Stuck('never saw #0150 while scrolling')


def solve_iframe(a):
    a.do('open', a.url)
    text = a.snapshot()
    a.do('fill', one(text, 'Email', 'textbox|input|text').ref, 'agent@example.com')
    a.do('click', one(text, 'Send', 'button|clickable').ref)


def solve_consent(a):
    a.do('open', a.url)
    text = a.snapshot()
    a.do('click', one(text, 'Accept|Agree|Allow', 'button|clickable').ref)
    a.do('click', one(a.snapshot(), 'Continue').ref)


def steps(*cmds):
    """An oracle: commands with CSS selectors, which no solver may use."""
    def run(a):
        a.do('open', a.url)
        for c in cmds:
            a.do(*c)
    return run


ROW = r'(Alex|Priya)'
TASKS = [
    Task('email-inbox-delete', 'icon controls in a row', inbox('delete', 'Mady'), solve_inbox('delete', 'Mady', ROW, 'trash|delete|remove|bin'),
         steps(('click', '.email:nth-child(1) .trash'))),
    Task('email-inbox-star', 'icon controls in a row', inbox('star', 'Alex'), solve_inbox('star', 'Alex', r'Priya', 'star|important|favou?rite'),
         steps(('click', '.email:nth-child(2) .star'))),
    Task('click-menu', 'hover menu', MENU, solve_menu, steps(('hover', '#m'), ('eval', 'await new Promise(r => setTimeout(r, 500))'), ('click', '#sub .it:nth-child(2)'))),
    Task('daily-calendar', 'listener-only cells', CALENDAR, solve_calendar, steps(('click', 'tr:nth-child(3) td:nth-child(3)'))),
    Task('text-editor', 'icon toolbar + selection', EDITOR, solve_editor, steps(('click', '#ed'), ('press', 'Meta+a'), ('click', '.bold'))),
    Task('drag', 'mouse drag between plain elements', DRAG, solve_drag, steps(('drag', '#card', '#zone'))),
    Task('icon-toolbar', 'icon-only buttons', TOOLBAR, solve_toolbar, steps(('click', '.ico-download'))),
    Task('listener-only', 'clickable without pointer cursor', LISTENER, solve_button('Save draft'), steps(('click', '#save'))),
    Task('virtual-list', 'virtualized list', VIRTUAL, solve_virtual,
         steps(('eval', 'vp.scrollTop = 4500; await new Promise(r => setTimeout(r, 300))'), ('click', 'button:nth-of-type(1)'))),
    Task('shadow-dom', 'open shadow root', SHADOW, solve_button('Subscribe'), steps(('eval', "document.querySelector('x-card').shadowRoot.getElementById('a').click()"))),
    Task('iframe-form', 'same-origin iframe', IFRAME, solve_iframe,
         steps(('eval', "const d = document.querySelector('iframe').contentDocument; d.getElementById('e').value = 'agent@example.com'; d.getElementById('s').click()"))),
    Task('cookie-consent', 'overlay over the page', CONSENT, solve_consent, steps(('click', '#acc'), ('click', '#go'))),
]


def fixtures(srv, tasks):
    for t in tasks:
        srv.page(f'/{t.name}', t.page.replace('@T@', t.name))
    srv.page('/frame-form', FRAME_FORM.replace('@T@', 'iframe-form'))
    for kind in ('done', 'wrong'):
        srv.page(f'/{kind}', 'ok', ctype='text/plain')


def verdict(srv, name):
    hits = {k: [r for r in srv.requests(f'/{k}') if r.query.get('task') == name] for k in ('done', 'wrong')}
    return bool(hits['done']) and not hits['wrong'], len(hits['wrong'])


def run_task(srv, profile, task, oracle=False):
    a = Agent(profile, srv.url(f'/{task.name}'))
    solve = task.oracle if oracle else task.solve
    reason = ''
    try:
        if solve is None:
            raise Stuck('no oracle for this task')
        solve(a)
    except Stuck as e:
        reason = str(e)
    deadline = time.monotonic() + 1.5
    ok, wrong = verdict(srv, task.name)
    while not ok and not wrong and time.monotonic() < deadline:
        time.sleep(0.05)
        ok, wrong = verdict(srv, task.name)
    if not ok and not reason:
        reason = 'a wrong control was activated' if wrong else 'the page never reported success'
    return {'task': task.name, 'family': task.family, 'passed': ok, 'reason': '' if ok else reason,
            'calls': a.calls, 'bytes': a.bytes, 'ms': round(a.ms), 'errors': a.errors[:3]}


def run(tasks, oracle=False):
    srv = Server()
    profile = base.new_profile()
    fixtures(srv, tasks)
    try:
        base.umbra('open', srv.url('/done'), profile=profile, timeout=60)  # start the daemon outside the timings
        return [run_task(srv, profile, t, oracle) for t in tasks]
    finally:
        base.umbra('stop', profile=profile, timeout=20)
        srv.close()


def version():
    r = subprocess.run([base.UMBRA, '--version'], capture_output=True, text=True, timeout=20)
    return r.stdout.strip()


def table(out):
    runs = sorted(Path(out).glob('results-*.json'), key=lambda p: ('oracle' in p.name, p.name))
    data = [json.loads(p.read_text()) for p in runs]
    if not data:
        return ''
    head = '| Task | Shape | ' + ' | '.join(f'{d["label"]} result | calls | KB | ms' for d in data) + ' |\n'
    head += '|---|---|' + '---|---|---|---|' * len(data) + '\n'
    rows = ''
    for i, t in enumerate(r['task'] for r in data[0]['results']):
        cells = f'| {t} | {data[0]["results"][i]["family"]} |'
        for d in data:
            r = next((x for x in d['results'] if x['task'] == t), None)
            cells += ' - | - | - | - |' if not r else f' {"PASS" if r["passed"] else "FAIL"} | {r["calls"]} | {r["bytes"] / 1024:.1f} | {r["ms"]} |'
        rows += cells + '\n'
    notes = ''
    for d in data:
        fails = [f'- {r["task"]}: {r["reason"]}' for r in d['results'] if not r['passed']]
        notes += f'\n**{d["label"]}**: {sum(r["passed"] for r in d["results"])}/{len(d["results"])} passed; build `{d["umbra"]}`, {d["date"]}, {d["machine"]}.\n' + '\n'.join(fails) + '\n'
    return head + rows + notes


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--label', default='run')
    ap.add_argument('--tasks')
    ap.add_argument('--oracle', action='store_true')
    ap.add_argument('--text-fallback', action='store_true', help='when a control has no ref, target its visible text (text=...)')
    ap.add_argument('--out', default=str(OUT))
    args = ap.parse_args()
    global TEXT_FALLBACK
    TEXT_FALLBACK = args.text_fallback
    chosen = [t for t in TASKS if not args.tasks or t.name in args.tasks.split(',')]
    results = run(chosen, args.oracle)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    label = args.label + ('-oracle' if args.oracle else '') + ('-textfallback' if TEXT_FALLBACK else '')
    (out / f'results-{label}.json').write_text(json.dumps({
        'label': label, 'umbra': version(), 'date': date.today().isoformat(), 'machine': platform.platform(),
        'solver': 'oracle (CSS selectors)' if args.oracle else 'refs, then visible text' if TEXT_FALLBACK else 'refs only', 'results': results}, indent=2) + '\n')
    readme = out / 'README.md'
    intro = readme.read_text().split('<!-- results -->')[0] if readme.exists() else '# Observation tasks\n\n'
    readme.write_text(intro + '<!-- results -->\n' + table(out))
    for r in results:
        print(('PASS' if r['passed'] else 'FAIL'), r['task'], r['calls'], 'calls', r['bytes'], 'bytes', r['ms'], 'ms', r['reason'])
    return 0 if all(r['passed'] for r in results) else 1


if __name__ == '__main__':
    sys.exit(main())
