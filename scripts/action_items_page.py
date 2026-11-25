#!/usr/bin/env python3
"""Build the page version of docs/action-items.md (one self-contained HTML file for a claude.ai artifact).

  scripts/action_items_page.py [out.html]      default: ./action-items.html

The Markdown file is the source: edit its Status column there and run this again. Item tables (sections U, B, C, M, S,
X, W) become filterable rows; everything else is converted as it stands.
"""
import html
import re
import sys
import datetime

SRC = __file__.rsplit('/scripts/', 1)[0] + '/docs/action-items.md'
TRACKS = {'U': 'Decisions and people', 'B': 'Documents and builds', 'C': 'Paper framing', 'M': 'Measurements: must',
          'S': 'Measurements: should', 'X': 'Optional and stretch', 'W': 'Writing'}
DEFAULT_PRI = {'U': 'decision', 'M': 'must', 'S': 'should', 'X': 'optional', 'W': 'must'}


def inline(s):
    s = html.escape(s, quote=False)
    s = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'\1', s)          # repository links do not resolve on the page
    s = re.sub(r'`([^`]+)`', r'<code>\1</code>', s)
    s = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', s)
    s = re.sub(r'(?<![\w*])\*([^*]+)\*(?![\w*])', r'<em>\1</em>', s)
    return s


def cells(line):
    return [c.strip() for c in line.strip().strip('|').split('|')]


def blocks(lines):
    """Markdown lines -> list of ('p'|'ul'|'ol'|'table', payload)."""
    out, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
        elif ln.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].startswith('|'):
                rows.append(cells(lines[i]))
                i += 1
            out.append(('table', [rows[0]] + rows[2:]))
        elif re.match(r'(- |\d+\. )', ln):
            kind = 'ul' if ln.startswith('- ') else 'ol'
            items = []
            while i < len(lines) and lines[i].strip() and (re.match(r'(- |\d+\. )', lines[i]) or lines[i].startswith(' ')):
                if re.match(r'(- |\d+\. )', lines[i]):
                    items.append(re.sub(r'^(- |\d+\. )', '', lines[i]))
                else:
                    items[-1] += ' ' + lines[i].strip()
                i += 1
            out.append((kind, items))
        else:
            para = []
            while i < len(lines) and lines[i].strip() and not lines[i].startswith('|') and not re.match(r'(- |\d+\. )', lines[i]):
                para.append(lines[i].strip())
                i += 1
            out.append(('p', ' '.join(para)))
    return out


def render(bl):
    h = []
    for kind, x in bl:
        if kind == 'p':
            h.append(f'<p>{inline(x)}</p>')
        elif kind in ('ul', 'ol'):
            h.append(f'<{kind}>' + ''.join(f'<li>{inline(i)}</li>' for i in x) + f'</{kind}>')
        else:
            head = ''.join(f'<th>{inline(c)}</th>' for c in x[0])
            body = ''.join('<tr>' + ''.join(f'<td>{inline(c)}</td>' for c in r) + '</tr>' for r in x[1:])
            h.append(f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')
    return '\n'.join(h)


def status_class(s):
    s = s.lower()
    for key, cls in (('done', 'done'), ('started', 'started'), ('drafted', 'started'), ('waits', 'waiting'), ('standing', 'standing')):
        if s.startswith(key):
            return cls
    return 'open'


def items_of(track, table):
    head = [c.lower() for c in table[0]]
    col = {name: next((i for i, c in enumerate(head) if c.startswith(name)), None)
           for name in ('id', 'item', 'pri', 'effort', 'needs', 'when', 'status', 'who')}
    out = []
    for r in table[1:]:
        g = lambda k: r[col[k]] if col[k] is not None and col[k] < len(r) else ''  # noqa: E731
        out.append(dict(id=g('id'), track=track, text=g('item'), pri=g('pri') or DEFAULT_PRI[track], effort=g('effort'),
                        needs=g('needs') or g('when'), needs_label='when' if col['when'] is not None else 'needs', who=g('who'),
                        status=g('status') or 'open'))
    return out


def item_html(it):
    meta = [f'<span class="pill pri-{it["pri"]}">{it["pri"]}</span>']
    if it.get('who'):
        meta.append(f'<span class="m"><b>who</b> {inline(it["who"])}</span>')
    if it['effort']:
        meta.append(f'<span class="m"><b>effort</b> {inline(it["effort"])}</span>')
    if it['needs'] and it['needs'] != '-':
        meta.append(f'<span class="m"><b>{it["needs_label"]}</b> {inline(it["needs"])}</span>')
    sc = status_class(it['status'])
    return (f'<article class="item" data-track="{it["track"]}" data-pri="{it["pri"]}" data-status="{sc}">'
            f'<div class="id">{it["id"]}</div><div class="body"><p>{inline(it["text"])}</p>'
            f'<div class="meta">{"".join(meta)}</div></div>'
            f'<div class="status st-{sc}">{inline(it["status"])}</div></article>')


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'action-items.html'
    text = open(SRC).read()
    parts = re.split(r'^## ', text, flags=re.M)
    intro = parts[0].split('\n', 1)[1]
    sec = {}
    order = []
    for p in parts[1:]:
        title, body = p.split('\n', 1)
        sec[title.strip()] = body.split('\n')
        order.append(title.strip())
    find = lambda start: next(t for t in order if t.startswith(start))  # noqa: E731

    items, track_html = [], []
    for t in order:
        m = re.match(r'([UBCMSXW])\. ', t)
        if not m:
            continue
        table = next(x for k, x in blocks(sec[t]) if k == 'table')
        its = items_of(m[1], table)
        items += its
        track_html.append(f'<section class="track" data-track="{m[1]}"><h3><span class="tk">{m[1]}</span>{TRACKS[m[1]]}'
                          f'<span class="n">{len(its)}</span></h3>' + ''.join(item_html(i) for i in its) + '</section>')
    countable = [i for i in items if status_class(i['status']) != 'standing']
    done = sum(status_class(i['status']) == 'done' for i in countable)
    started = sum(status_class(i['status']) == 'started' for i in countable)

    stand = blocks(sec[find('Where things stand')])
    risks = next(x for k, x in stand if k == 'ol')
    frame = next(x for k, x in blocks(sec[find('The frame')]) if k == 'table')
    order_bl = blocks(sec['Order'])
    steps = next(x for k, x in order_bl if k == 'ol')
    totals = next(x for k, x in order_bl if k == 'p')

    def chip(group, val, label, on=False):
        return (f'<button type="button" class="chip" data-group="{group}" data-val="{val}" '
                f'aria-pressed="{"true" if on else "false"}">{label}</button>')
    filters = ('<div class="fg"><span class="fl">Track</span>' + chip('track', '', 'All', True)
               + ''.join(chip('track', k, k) for k in TRACKS) + '</div>'
               '<div class="fg"><span class="fl">Priority</span>' + chip('pri', '', 'All', True)
               + ''.join(chip('pri', k, k) for k in ('must', 'should', 'optional', 'decision')) + '</div>'
               '<div class="fg"><span class="fl">Status</span>' + chip('status', '', 'All', True)
               + ''.join(chip('status', k, k) for k in ('open', 'started', 'waiting', 'done')) + '</div>'
               '<div class="fg grow"><label class="fl" for="q">Find</label>'
               '<input id="q" type="search" placeholder="M3, trace, firmware" autocomplete="off"></div>')

    def details(title, key, opened=False):
        return (f'<details{" open" if opened else ""}><summary>{html.escape(title)}</summary>'
                f'{render(blocks(sec[find(key)]))}</details>')

    page = TEMPLATE
    for k, v in {
        '@@DATE@@': datetime.date.today().isoformat(),
        '@@INTRO@@': render(blocks(intro.split('\n'))[:1]),
        '@@TOTAL@@': str(len(countable)), '@@DONE@@': str(done), '@@STARTED@@': str(started),
        '@@PCT@@': f'{100 * done / max(1, len(countable)):.1f}',
        '@@FRAME@@': ''.join(f'<div><dt>{inline(r[0])}</dt><dd><strong>{inline(r[1])}</strong><span>{inline(r[2])}</span></dd></div>'
                             for r in frame[1:]),
        '@@RISKS@@': ''.join(f'<li>{inline(r)}</li>' for r in risks),
        '@@STEPS@@': ''.join(f'<li>{inline(s)}</li>' for s in steps),
        '@@TOTALS@@': inline(totals),
        '@@FILTERS@@': filters,
        '@@TRACKS@@': '\n'.join(track_html),
        '@@CLAIMS@@': render(blocks(sec[find("The paper's claims")])),
        '@@HOW@@': render(blocks(sec[find('How to read')])),
        '@@MORE@@': details('Standing risks', 'Standing risks') + details('Old work-plan rows: where each went', 'Old work-plan rows')
                    + details('Open points of the findings: where each went', 'Open points')
                    + details('Caveats the paper has to carry', 'Caveats'),
    }.items():
        page = page.replace(k, v)
    open(out, 'w').write(page)
    print(f'{out}: {len(items)} items, {done} done, {len(page) // 1024} KB')


TEMPLATE = r'''<title>mu_sq Action Items</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Sans+Condensed:wght@500;600&display=swap">
<style>
/* Layout: one reading column; a sticky filter bar over a ledger of items grouped by track, reference tables folded below. */
:root {
  --bg: #f4f6f8; --surface: #ffffff; --ink: #18222d; --muted: #5b6876; --line: #d7dde4; --accent: #0f6a86;
  --accent-soft: #dcecf1; --must: #8a2f1d; --must-soft: #f6e3de; --should: #7a5a06; --should-soft: #f5ebcd;
  --optional: #55606c; --optional-soft: #e6eaee; --done: #1f6b43; --done-soft: #dcefe4;
  --sans: "IBM Plex Sans", "Segoe UI", system-ui, sans-serif;
  --cond: "IBM Plex Sans Condensed", "IBM Plex Sans", "Arial Narrow", system-ui, sans-serif;
  --mono: "IBM Plex Mono", ui-monospace, "SFMono-Regular", Menlo, monospace;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg: #11161c; --surface: #19212a; --ink: #e4e9ee; --muted: #9aa7b4; --line: #2c3742; --accent: #6cc3dc;
  --accent-soft: #163743; --must: #f0a493; --must-soft: #43201a; --should: #e6c66a; --should-soft: #3b3112;
  --optional: #aab5c0; --optional-soft: #26303a; --done: #7fd0a2; --done-soft: #173527; color-scheme: dark } }
:root[data-theme="dark"] {
  --bg: #11161c; --surface: #19212a; --ink: #e4e9ee; --muted: #9aa7b4; --line: #2c3742; --accent: #6cc3dc;
  --accent-soft: #163743; --must: #f0a493; --must-soft: #43201a; --should: #e6c66a; --should-soft: #3b3112;
  --optional: #aab5c0; --optional-soft: #26303a; --done: #7fd0a2; --done-soft: #173527; color-scheme: dark }
body { background: var(--bg); color: var(--ink); font-family: var(--sans); font-size: 15px; line-height: 1.5; }
.wrap { max-width: 980px; margin: 0 auto; padding-block: 28px 64px;
  padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px));
  display: flex; flex-direction: column; gap: 28px; }
h1, h2, h3 { font-family: var(--cond); font-weight: 600; text-wrap: balance; margin: 0; }
h1 { font-size: 2rem; line-height: 1.15; letter-spacing: -0.01em; }
h2 { font-size: 1.3rem; }
h3 { font-size: 1.05rem; display: flex; align-items: center; gap: 10px; }
p { margin: 0; }
code { font-family: var(--mono); font-size: 0.88em; background: var(--optional-soft); padding: 0 4px; border-radius: 3px; overflow-wrap: anywhere; }
.lede { color: var(--muted); max-width: 68ch; }
.eyebrow { font-family: var(--mono); font-size: 0.75rem; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); }
header { display: flex; flex-direction: column; gap: 12px; }
.progress { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-family: var(--mono); font-size: 0.85rem; color: var(--muted); }
.bar { flex: 1 1 180px; height: 8px; background: var(--optional-soft); border-radius: 4px; overflow: hidden; min-width: 120px; }
.bar i { display: block; height: 100%; width: @@PCT@@%; min-width: 4px; background: var(--done); }
section.block { display: flex; flex-direction: column; gap: 12px; }
dl.frame { margin: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 1px; background: var(--line); border: 1px solid var(--line); }
dl.frame > div { background: var(--surface); padding: 12px 14px; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
dl.frame dt { font-family: var(--mono); font-size: 0.72rem; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
dl.frame dd { margin: 0; display: flex; flex-direction: column; gap: 4px; }
dl.frame dd span { color: var(--muted); font-size: 0.88rem; }
ol.risks { margin: 0; padding: 0; list-style: none; counter-reset: r; display: flex; flex-direction: column; gap: 10px; }
ol.risks li { counter-increment: r; background: var(--must-soft); border-left: 4px solid var(--must); padding: 10px 14px 10px 44px; position: relative; }
ol.risks li::before { content: counter(r); position: absolute; left: 14px; top: 9px; font-family: var(--mono); font-weight: 600; color: var(--must); }
ol.steps { margin: 0; padding-left: 1.4em; display: flex; flex-direction: column; gap: 6px; max-width: 80ch; }
.totals { color: var(--muted); font-size: 0.92rem; max-width: 80ch; }
.filters { position: sticky; top: env(safe-area-inset-top, 0px); z-index: 5; background: var(--bg); border-block: 1px solid var(--line);
  padding-block: 10px; display: flex; flex-wrap: wrap; gap: 8px 18px; }
body::before { content: ""; position: fixed; inset: 0 0 auto; height: env(safe-area-inset-top, 0px); z-index: 10; background: var(--bg); }
.fg { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; min-width: 0; }
.fg.grow { flex: 1 1 200px; }
.fl { font-family: var(--mono); font-size: 0.72rem; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); margin-right: 4px; }
.chip { font: 500 0.8rem var(--mono); color: var(--ink); background: var(--surface); border: 1px solid var(--line); border-radius: 3px; padding: 3px 8px; cursor: pointer; }
.chip[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: var(--bg); }
.chip:focus-visible, #q:focus-visible, summary:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
#q { flex: 1 1 140px; min-width: 0; font: 0.9rem var(--sans); color: var(--ink); background: var(--surface); border: 1px solid var(--line); border-radius: 3px; padding: 4px 8px; }
.track { display: flex; flex-direction: column; }
.track h3 { padding: 18px 0 8px; border-bottom: 2px solid var(--ink); }
.tk { font-family: var(--mono); background: var(--ink); color: var(--bg); padding: 0 7px; border-radius: 3px; }
.track h3 .n { margin-left: auto; font: 400 0.8rem var(--mono); color: var(--muted); }
.item { display: grid; grid-template-columns: 3.2rem minmax(0, 1fr) 8.5rem; gap: 12px; padding: 12px 0; border-bottom: 1px solid var(--line); align-items: start; }
.item .id { font: 600 0.95rem var(--mono); color: var(--accent); }
.item .body { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
.item .body p { max-width: 72ch; }
.meta { display: flex; flex-wrap: wrap; gap: 4px 14px; align-items: center; font-size: 0.82rem; color: var(--muted); }
.meta b { font: 500 0.7rem var(--mono); letter-spacing: 0.05em; text-transform: uppercase; margin-right: 3px; }
.pill { font: 500 0.72rem var(--mono); letter-spacing: 0.04em; text-transform: uppercase; padding: 1px 7px; border-radius: 3px; }
.pri-must { background: var(--must-soft); color: var(--must); }
.pri-should { background: var(--should-soft); color: var(--should); }
.pri-optional { background: var(--optional-soft); color: var(--optional); }
.pri-decision { background: var(--accent-soft); color: var(--accent); }
.status { font: 500 0.78rem var(--mono); text-align: right; color: var(--muted); overflow-wrap: anywhere; }
.st-done { color: var(--done); }
.st-done::before { content: "✓ "; }
.st-started { color: var(--accent); }
.item[data-status="done"] .body p { color: var(--muted); }
.empty { padding: 24px 0; color: var(--muted); }
.scroll { overflow-x: auto; border: 1px solid var(--line); background: var(--surface); }
table { border-collapse: collapse; width: 100%; font-size: 0.88rem; font-variant-numeric: tabular-nums; }
th, td { text-align: left; vertical-align: top; padding: 8px 10px; border-bottom: 1px solid var(--line); min-width: 5rem; }
th { font: 500 0.72rem var(--mono); letter-spacing: 0.05em; text-transform: uppercase; color: var(--muted); background: var(--bg); }
tbody tr:last-child td { border-bottom: 0; }
details { border-top: 1px solid var(--line); padding-block: 10px; }
details > * + * { margin-top: 10px; }
summary { font: 600 1.05rem var(--cond); cursor: pointer; }
details ul, .how ul { margin: 0; padding-left: 1.2em; display: flex; flex-direction: column; gap: 4px; max-width: 80ch; }
footer { color: var(--muted); font-size: 0.82rem; border-top: 1px solid var(--line); padding-top: 12px; }
@media (max-width: 620px) {
  h1 { font-size: 1.6rem; }
  .item { grid-template-columns: 2.8rem minmax(0, 1fr); }
  .item .status { grid-column: 2; text-align: left; }
}
</style>
<div class="wrap">
<header>
  <span class="eyebrow">musq-testapp · generated @@DATE@@ from docs/action-items.md</span>
  <h1>What is left to finish mu_sq and write the paper</h1>
  <div class="lede">@@INTRO@@</div>
  <div class="progress"><span>@@DONE@@ of @@TOTAL@@ done · @@STARTED@@ started</span><span class="bar"><i></i></span></div>
</header>
<section class="block"><h2>The frame</h2><dl class="frame">@@FRAME@@</dl></section>
<section class="block"><h2>Three risks to the story, settled first</h2><ol class="risks">@@RISKS@@</ol></section>
<section class="block"><h2>Order</h2><ol class="steps">@@STEPS@@</ol><p class="totals">@@TOTALS@@</p></section>
<section class="block"><h2>The items</h2><div class="how">@@HOW@@</div>
  <div class="filters" role="group" aria-label="Filter the items">@@FILTERS@@</div>
  <div id="tracks">@@TRACKS@@</div><p class="empty" id="empty" hidden>No item matches these filters.</p>
</section>
<section class="block"><h2>The paper's claims and what each still lacks</h2>@@CLAIMS@@</section>
<section class="block"><h2>Reference</h2>@@MORE@@</section>
<footer>The Markdown file in the repository is the source. This page is rebuilt from it with scripts/action_items_page.py.</footer>
</div>
<script>
(function () {
  var state = { track: '', pri: '', status: '', q: '' };
  try { var saved = JSON.parse(localStorage.getItem('ai-filters') || 'null'); if (saved) for (var k in state) if (typeof saved[k] === 'string') state[k] = saved[k]; } catch (e) {}
  var chips = [].slice.call(document.querySelectorAll('.chip')), q = document.getElementById('q');
  function apply() {
    var needle = state.q.trim().toLowerCase(), any = false;
    document.querySelectorAll('.track').forEach(function (tr) {
      var shown = 0;
      tr.querySelectorAll('.item').forEach(function (it) {
        var ok = (!state.track || it.dataset.track === state.track) && (!state.pri || it.dataset.pri === state.pri) &&
                 (!state.status || it.dataset.status === state.status) && (!needle || it.textContent.toLowerCase().indexOf(needle) >= 0);
        it.hidden = !ok; if (ok) shown++;
      });
      tr.hidden = !shown; if (shown) any = true;
    });
    document.getElementById('empty').hidden = any;
    chips.forEach(function (c) { c.setAttribute('aria-pressed', state[c.dataset.group] === c.dataset.val ? 'true' : 'false'); });
    try { localStorage.setItem('ai-filters', JSON.stringify(state)); } catch (e) {}
  }
  chips.forEach(function (c) { c.addEventListener('click', function () { state[c.dataset.group] = c.dataset.val; apply(); }); });
  q.value = state.q;
  q.addEventListener('input', function () { state.q = q.value; apply(); });
  apply();
})();
</script>
'''

if __name__ == '__main__':
    main()
