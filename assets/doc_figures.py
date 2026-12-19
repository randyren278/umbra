#!/usr/bin/env python3
"""Redraw the README's benchmark panels, and the hero's caption, from the measurement JSON they report."""
import hashlib
import html
import json
import math
import re
import statistics
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path

import low_memory
from build import BLUE, CYAN, VIOLET, PAPER, MUTED, DIM, SANS
from doc_style import card, svg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = HERE / 'docs'


def plain(value):
    value = re.sub(r'<br\s*/?>', '\n', value, flags=re.I)
    value = re.sub(r'!?\[([^]]+)\]\([^)]+\)', r'\1', value)
    value = re.sub(r'</?(?:strong|em|b|i|sup|sub)>', '', value)
    return html.unescape(value.replace('`', '').replace('**', '').replace('\\|', '|')).strip()


def lines(value, width, size):
    return [part for paragraph in plain(value).splitlines() for part in (textwrap.wrap(paragraph, max(8, int(width / (size * .64))), break_long_words=True, break_on_hyphens=False) or [''])]


def text(x, y, value, size=24, color=PAPER, width=1104, weight=400):
    return f'<text x="{x:g}" y="{y:g}" font-family="{SANS}" font-size="{size}" font-weight="{weight}" fill="{color}" data-max-width="{width:g}">{html.escape(str(value))}</text>'


def paragraph(x, y, value, width, size=24, color=PAPER, weight=400):
    wrapped = lines(value, width, size)
    return ''.join(text(x, y + n * (size + 10), line, size, color, width, weight) for n, line in enumerate(wrapped)), len(wrapped) * (size + 10)


def frame(width, height, title, desc, body):
    return svg(width, height, html.escape(title), html.escape(desc), card(width, height) + body)


def token_result():
    """The audited token benchmark: (results, median total per arm, the percent fewer tokens it supports)."""
    token_path = ROOT / 'docs/evaluation/observation-tokens/results.json'
    token_data = json.loads(token_path.read_text())
    audit = json.loads(token_path.with_name('verification.json').read_text())
    assert audit['resultsSha256'] == hashlib.sha256(token_path.read_bytes()).hexdigest() and not audit['errors']
    assert token_data['eligibleForHeadline'] and not token_data['pilot'] and not token_data['errors']
    summaries = token_data['summary']
    assert len(token_data['runs']) == 9 and all(len(r['states']) == 27 and not r['errors'] for r in token_data['runs'])
    totals = {arm: statistics.median(summaries[arm]['tokens']) for arm in summaries}
    reduction = math.floor(100 * min(1 - max(summaries['umbra']['tokens']) / min(summaries[arm]['tokens']) for arm in ['chromium', 'webkit']))
    assert reduction >= 10
    return token_data, totals, reduction


# The hero shows only the metrics where Umbra beats both Playwright browsers by at least this much.
STRONG = 3


def hero_picture(mobile):
    data = json.loads((ROOT / 'docs/evaluation/latency/results.json').read_text())
    assert not data['errors']
    width, margin = (600, 36) if mobile else (1200, 48)
    usable = width - 2 * margin
    metrics = [('click', 'CLICKS + DOM UPDATE', 'clicks', BLUE), ('snapshot', 'ACCESSIBILITY SNAPSHOTS', 'page reads', VIOLET)]
    values = {metric: {key: data['metrics'][metric][key]['p50'] for key in ('umbra_socket', 'chromium', 'webkit')} for metric, *_ in metrics}
    for metric, v in values.items():
        assert min(v['chromium'], v['webkit']) >= STRONG * v['umbra_socket'], f'{metric} is not a strong bar'
    lead = values['click']
    title = f"{math.floor(lead['chromium'] / lead['umbra_socket'])}× faster clicks than Playwright."
    body, used = paragraph(margin, 84, title, usable, 40 if mobile else 48, PAPER, 700)
    y = 84 + used
    chunk, used = paragraph(margin, y, 'Your agent spends its time deciding, not waiting on the browser.', usable, 24, MUTED)
    body += chunk
    top = y + used + 22
    cell_width = usable if mobile else (usable - 24) / 2
    descriptions, bottom = [], top
    for index, (metric, label, noun, color) in enumerate(metrics):
        v = values[metric]
        native, chromium, webkit = v['umbra_socket'], v['chromium'], v['webkit']
        x = margin if mobile else margin + index * (cell_width + 24)
        card_y = bottom + 24 * index if mobile else top
        inner = cell_width - 48
        benefit = f'100 {noun}: {100 * native / 1000:.2f}\u00a0s in Umbra, {100 * chromium / 1000:.2f}\u00a0s in Playwright Chromium.'
        cell = text(x + 24, card_y + 36, label, 20, color, inner, 650)
        cell += text(x + 24, card_y + 116, f'{chromium / native:.1f}×', 78, PAPER, inner, 700)
        cell += text(x + 24, card_y + 154, 'faster than Playwright Chromium', 22, MUTED, inner)
        cell += text(x + 24, card_y + 190, f'{webkit / native:.1f}× vs Playwright WebKit', 22, color, inner, 600)
        chunk, used = paragraph(x + 24, card_y + 232, benefit, inner, 20, PAPER)
        cell += chunk
        bars = card_y + 232 + used + 18
        for row, (name, value, fill) in enumerate([('Umbra', native, CYAN), ('Playwright Chromium', chromium, BLUE), ('Playwright WebKit', webkit, VIOLET)]):
            baseline = bars + row * 44
            cell += text(x + 24, baseline, name, 20, MUTED, inner - 112)
            cell += text(x + cell_width - 120, baseline, f'{value:.2f} ms', 20, PAPER, 100)
            cell += f'<rect x="{x + 24:g}" y="{baseline + 10:g}" width="{inner:g}" height="6" rx="3" fill="#ffffff" fill-opacity="0.08"/>'
            cell += f'<rect x="{x + 24:g}" y="{baseline + 10:g}" width="{inner * value / max(native, chromium, webkit):g}" height="6" rx="3" fill="{fill}"/>'
        height = bars + 3 * 44 - card_y
        body += f'<rect x="{x:g}" y="{card_y:g}" width="{cell_width:g}" height="{height:g}" rx="18" fill="#11192b" stroke="#2f3b55"/>' + cell
        bottom = max(bottom, card_y + height)
        descriptions.append(f'{label}: Umbra {native:.2f} ms; Playwright Chromium {chromium:.2f} ms ({chromium / native:.1f}×); Playwright WebKit {webkit:.2f} ms ({webkit / native:.1f}×). {benefit}')
    return frame(width, bottom + 36, title, title + ' ' + ' '.join(descriptions), body)


def hero_caption():
    """The markdown under the hero: its one-line caption, then the token claim, both from the data they report."""
    data = json.loads((ROOT / 'docs/evaluation/latency/results.json').read_text())
    token_data, _, reduction = token_result()
    states = token_data['summary']['umbra']['statesPerRepeat']
    return (f"*Local pages, over the daemon socket · {data['runs']}-run medians · {data['machine']['cpu']}. "
            f"A CLI call costs more, and a real site adds its own load time.* [Every benchmark and its caveats](#full-benchmarks)\n\n"
            f"**{reduction}% fewer tokens than Playwright MCP** across a {states}-state task with `observe`: "
            f"cheaper agent runs, and more of the context window left for the work.")


def competitive_picture(mobile):
    data = json.loads((ROOT / 'docs/evaluation/latency/results.json').read_text())
    assert not data['errors']
    width, margin = (600, 36) if mobile else (1200, 48)
    usable = width - 2 * margin
    title = 'Built for the agent loop.'
    body, used = paragraph(margin, 74, title, usable, 38, PAPER, 700)
    y = 74 + used
    chunk, used = paragraph(margin, y, 'Read. Click. Fill. Capture.', usable, 24, MUTED)
    body += chunk
    top = y + used + 26
    cell_width = usable if mobile else (usable - 24) / 2
    descriptions = []
    metrics = [('click', 'CLICKS + DOM UPDATE', BLUE, 'webkit'),
               ('snapshot', 'ACCESSIBILITY SNAPSHOTS', VIOLET, 'webkit'),
               ('fill', 'CONTROLLED FORM FILLING', CYAN, 'webkit'),
               ('screenshot', 'PNG SCREENSHOTS', BLUE, 'chromium')]
    for index, (metric, label, color, primary) in enumerate(metrics):
        values = data['metrics'][metric]
        native = values['umbra_socket']['p50']
        chromium, webkit = values['chromium']['p50'], values['webkit']['p50']
        for key in ['umbra_socket', 'chromium', 'webkit']:
            assert len(values[key]['samples']) == data['runs']
        assert webkit > native and chromium > native
        x = margin if mobile else margin + (index % 2) * (cell_width + 24)
        card_y = top + (index if mobile else index // 2) * 404
        first, second = (webkit, chromium) if primary == 'webkit' else (chromium, webkit)
        first_name, second_name = ('WebKit', 'Chromium') if primary == 'webkit' else ('Chromium', 'WebKit')
        inner = cell_width - 48
        body += f'<rect x="{x:g}" y="{card_y:g}" width="{cell_width:g}" height="380" rx="18" fill="#11192b" stroke="#2f3b55"/>'
        body += text(x + 24, card_y + 36, label, 20, color, inner, 650)
        body += text(x + 24, card_y + 116, f'{first / native:.1f}×', 78, PAPER, inner, 700)
        body += text(x + 24, card_y + 154, f'faster than Playwright {first_name}', 22, MUTED, inner)
        body += text(x + 24, card_y + 190, f'{second / native:.1f}× vs Playwright {second_name}', 22, color, inner, 600)
        for row, (name, value, fill) in enumerate([('Umbra daemon', native, CYAN), ('Playwright Chromium', chromium, BLUE), ('Playwright WebKit', webkit, VIOLET)]):
            baseline = card_y + 234 + row * 48
            body += text(x + 24, baseline, name, 20, MUTED, inner - 112)
            body += text(x + cell_width - 120, baseline, f'{value:.2f} ms', 20, PAPER, 100)
            body += f'<rect x="{x + 24:g}" y="{baseline + 10:g}" width="{inner:g}" height="6" rx="3" fill="#ffffff" fill-opacity="0.08"/>'
            body += f'<rect x="{x + 24:g}" y="{baseline + 10:g}" width="{inner * value / max(native, chromium, webkit):g}" height="6" rx="3" fill="{fill}"/>'
        descriptions.append(f'{plain(label)}: Umbra {native:.2f} ms; Playwright Chromium {chromium:.2f} ms ({chromium / native:.1f}×); Playwright WebKit {webkit:.2f} ms ({webkit / native:.1f}×)')
    y = top + (1616 if mobile else 808) + 12
    footer = f"Same local fixtures · {data['runs']}-run medians · {data['machine']['cpu']} · recorded {data['date'][:10]}."
    scope = f"Umbra daemon socket vs Playwright {data['playwright']} drivers. Excludes fresh CLI/MCP overhead. Clicks include each tool’s actionability policy."
    for words in [footer, scope]:
        chunk, used = paragraph(margin, y, words, usable, 21, MUTED)
        body += chunk
        y += used + 8
    description = '; '.join(descriptions) + '. ' + footer + ' ' + scope
    token_data, totals, reduction = token_result()
    summaries = token_data['summary']
    y += 18
    token_top = y
    token_body = text(margin + 24, y + 38, 'STATEFUL MCP OBSERVATIONS', 20, CYAN, usable - 48, 650)
    token_body += text(margin + 24, y + 112, f'{reduction}% fewer tokens', 42 if mobile else 54, PAPER, usable - 48, 700)
    y += 156
    chunk, used = paragraph(margin + 24, y, 'vs Playwright MCP on Chromium and WebKit', usable - 48, 23, CYAN, 600)
    token_body += chunk; y += used + 12
    for name, arm, color in [('Umbra: deltas + full text', 'umbra', CYAN), ('Playwright Chromium', 'chromium', BLUE), ('Playwright WebKit', 'webkit', VIOLET)]:
        token_body += text(margin + 24, y, name, 20, MUTED, usable - 200)
        token_body += text(width - margin - 156, y, f'{totals[arm]:,.0f} tokens', 20, PAPER, 132)
        token_body += f'<rect x="{margin + 24}" y="{y + 10}" width="{usable - 48}" height="6" rx="3" fill="#ffffff" fill-opacity="0.08"/>'
        token_body += f'<rect x="{margin + 24}" y="{y + 10}" width="{(usable - 48) * totals[arm] / max(totals.values()):g}" height="6" rx="3" fill="{color}"/>'
        y += 48
    token_scope = [
        'Complete task prose, form state and actionable controls retained.',
        f"{summaries['umbra']['statesPerRepeat']} local states × {len(summaries['umbra']['tokens'])} repeats per browser · median totals · {token_data['tokenizer']['encoding']} · {token_data['recordedUTC'][:10]} UTC.",
        f"Umbra opt-in observe deltas + full text on every state vs Playwright MCP {token_data['environment']['playwrightMCP']} full snapshots. Initial/reset snapshots included. Canonical result JSON only; setup/actions excluded. Not total agent or billed tokens.",
    ]
    for words in token_scope:
        chunk, used = paragraph(margin + 24, y, words, usable - 48, 20, MUTED)
        token_body += chunk; y += used + 8
    body += f'<rect x="{margin}" y="{token_top}" width="{usable}" height="{y - token_top + 12}" rx="18" fill="#11192b" stroke="#2f3b55"/>' + token_body
    description += f' STATEFUL MCP OBSERVATIONS: {reduction}% fewer canonical result tokens vs Playwright MCP Chromium and WebKit; Umbra {totals["umbra"]:,.0f}, Chromium {totals["chromium"]:,.0f}, WebKit {totals["webkit"]:,.0f}. ' + ' '.join(token_scope)
    return frame(width, y + 36, title, description, body)


def why_picture(mobile):
    width, margin = (600, 36) if mobile else (1200, 48)
    usable = width - 2 * margin
    title = 'One session across your tools'
    body, used = paragraph(margin, 74, title, usable, 38, PAPER, 700)
    top = 74 + used + 14
    cell_width = usable if mobile else (usable - 24) / 2
    benefits = [
        ('Native to your Mac', 'WebKit is already there. A small Swift app gives your agent direct browser commands.'),
        ('Sign in once. Keep going.', 'Persistent accounts in Umbra’s own store. Your agents pick up the session across commands.'),
        ('Your screen stays yours', 'Browse invisibly in the background. Bring a page forward for sign-in or a human handoff.'),
        ('One session. Every tool.', 'Shell, MCP, Python, TypeScript and Swift share live tabs. Bring Codex, Claude Code or Cursor.'),
        ('Agents that work together', 'Named tabs, ownership leases, bounded admission, deadlines and cancellation coordinate parallel work.'),
        ('Read less. Do more.', 'Observe changes, extract typed records, batch checked steps and resume explicit checkpoints.'),
    ]
    descriptions = []
    for index, (heading, detail) in enumerate(benefits):
        x = margin if mobile else margin + (index % 2) * (cell_width + 24)
        card_y = top + (index if mobile else index // 2) * 244
        body += f'<rect x="{x:g}" y="{card_y:g}" width="{cell_width:g}" height="224" rx="18" fill="#11192b" stroke="#2f3b55"/>'
        chunk, used = paragraph(x + 24, card_y + 54, heading, cell_width - 48, 28, PAPER, 650)
        body += chunk
        chunk, _ = paragraph(x + 24, card_y + 54 + used + 8, detail, cell_width - 48, 23, MUTED)
        body += chunk
        descriptions.append(f'{heading.rstrip(".")}: {detail}')
    return frame(width, top + (6 if mobile else 3) * 244 + 12, title, ' '.join(descriptions), body)


def picture(desktop, mobile, document, alt):
    import os
    relative = lambda filename: Path(os.path.relpath(OUT / filename, (ROOT / document).parent)).as_posix()
    return f'<picture>\n  <source media="(max-width: 600px)" srcset="{relative(mobile)}">\n  <img src="{relative(desktop)}" width="100%" alt="{html.escape(alt, quote=True)}">\n</picture>'


README_PANELS = [
    ('hero-benchmark', hero_picture), ('competitive-benchmarks', competitive_picture), ('why-umbra', why_picture),
    ('low-memory-comparison', lambda mobile: low_memory.comparison(json.loads(low_memory.DATA.read_text()), mobile)),
    ('low-memory-reads', lambda mobile: low_memory.coverage(json.loads(low_memory.DATA.read_text()), mobile)),
]
CAPTIONS = {'hero-benchmark': hero_caption}


def readme_panels():
    """The README's panels as the measurement JSON draws them: (svg files, README blocks)."""
    files, blocks = {}, {}
    for kind, renderer in README_PANELS:
        names = []
        for mobile in (False, True):
            source = renderer(mobile)
            name = f'{kind}{"-mobile" if mobile else ""}-{hashlib.sha256(source.encode()).hexdigest()[:10]}.svg'
            files[name] = source; names.append(name)
        description = ET.fromstring(files[names[0]]).find('{http://www.w3.org/2000/svg}desc').text
        blocks[kind] = picture(*names, 'README.md', description) + (f'\n\n{CAPTIONS[kind]()}' if kind in CAPTIONS else '')
    return files, blocks


def main():
    files, blocks = readme_panels()
    readme = ROOT / 'README.md'
    source = readme.read_text()
    for kind, block in blocks.items():
        source = re.sub(r'<!-- runtime-panel: ' + kind + r' -->.*?<!-- /runtime-panel -->',
                        lambda _: f'<!-- runtime-panel: {kind} -->\n{block}\n<!-- /runtime-panel -->', source, flags=re.S)
    readme.write_text(source)
    for path in OUT.glob('*.svg'):
        if path.name not in files: path.unlink()
    for name, text in files.items(): (OUT / name).write_text(text)
    print(f'Drew {len(blocks)} README panels')


if __name__ == '__main__':
    main()
