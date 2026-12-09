"""
Render the logger health dashboard as one self-contained, interactive HTML page.

Design idea: a substation annunciator panel. Each logger is a "window" that
lights up amber or red when it needs attention. Under the board, a site-visit
planner puts calibration due dates and projected disk-full dates on one
12-month timeline, so visits can be combined.

How it is built
---------------
* Python renders ALL the content (cards, visit list). It works with
  JavaScript switched off, and the tests can check it.
* A small inline script (no libraries, no internet) adds the interactive
  parts: summary tiles that filter the board, search, sort, and the
  timeline chart with hover details.
* Text that comes from logger files is always escaped, both in the HTML and
  in the JSON the script reads.
* Every status is shown as icon + word + colour, so it still works in
  black-and-white print and for colour-blind readers.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from datetime import date, datetime, timedelta
from html import escape
from typing import Optional

from health import CRITICAL, GOOD, UNKNOWN, WARNING, LoggerHealth, Thresholds, gb

ICON = {GOOD: "✓", WARNING: "!", CRITICAL: "✕", UNKNOWN: "?"}
WORD = {GOOD: "OK", WARNING: "Warning", CRITICAL: "Action needed", UNKNOWN: "Unknown"}
PILL = {GOOD: "Healthy", WARNING: "Check soon", CRITICAL: "Action needed", UNKNOWN: "Unknown"}
PLANNER_DAYS = 365

CSS = """
/* VOICE: a calm engineering status board - the finding first, then what to do about it.
   IDEA: a substation annunciator panel; each logger is a window that lights when it needs you.
   PICTURE: the board of logger windows, then a site-visit planner timeline.
   COLOUR and TYPE: ultramarine band, white windows, fixed status colours always with icon + word; system sans.
   LAYOUT: band with finding and filter tiles; controls; board grid; planner and visit list; rules in the footer. */
:root {
  color-scheme: light;
  --page: #ffffff; --band: #1d2bd8; --band-ink: #ffffff; --band-ink-2: #d6dbff;
  --surface: #ffffff; --raised: #f5f6f8; --ink: #14110f; --ink-2: #5b5f6b;
  --hair: #e6e8ec; --border: rgba(20,17,15,0.13); --accent: #1d2bd8; --shadow: 0 1px 2px rgba(20,17,15,0.06), 0 4px 14px rgba(20,17,15,0.05);
  --good: #0aac23; --warning: #fbb315; --critical: #dc3c3d; --unknown: #8a8a8a;
  --tint-critical: #fdeaea; --tint-warning: #fff4d6; --tint-unknown: #f1f1f3; --tint-good: #ffffff;
  --track-good: #d3f0d9; --track-warning: #feecbf; --track-critical: #f7d2d2;
}
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --page: #0d0e18; --band: #18208f; --band-ink-2: #b9c0ff;
    --surface: #161827; --raised: #1d2033; --ink: #eceef6; --ink-2: #a3a8bb;
    --hair: #2a2d40; --border: rgba(255,255,255,0.11); --accent: #9aa5ff; --shadow: none;
    --unknown: #6f7385;
    --tint-critical: #3b1d24; --tint-warning: #3a311a; --tint-unknown: #23263a; --tint-good: #161827;
    --track-good: #1d3a26; --track-warning: #45391b; --track-critical: #4a2229;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --page: #0d0e18; --band: #18208f; --band-ink-2: #b9c0ff;
  --surface: #161827; --raised: #1d2033; --ink: #eceef6; --ink-2: #a3a8bb;
  --hair: #2a2d40; --border: rgba(255,255,255,0.11); --accent: #9aa5ff; --shadow: none;
  --unknown: #6f7385;
  --tint-critical: #3b1d24; --tint-warning: #3a311a; --tint-unknown: #23263a; --tint-good: #161827;
  --track-good: #1d3a26; --track-warning: #45391b; --track-critical: #4a2229;
}
* { box-sizing: border-box; min-width: 0; }
body { margin: 0; background: var(--page); color: var(--ink); overflow-x: clip;
       font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
[hidden] { display: none !important; }
.wrap { max-width: 1240px; margin: 0 auto; }

/* band: page name, the finding, filter tiles */
.band { background: var(--band); color: var(--band-ink); padding: 26px max(4vw, 16px) 24px; }
.band .name { margin: 0; font-size: 14px; color: var(--band-ink-2); }
.band h1 { margin: 4px 0 6px; font-size: clamp(26px, 4.2vw, 40px); line-height: 1.08; font-weight: 650; text-wrap: balance; }
.band .meta { margin: 0; font-size: 14px; color: var(--band-ink-2); }
.tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-top: 20px; }
.tile { font: inherit; color: var(--ink); text-align: left; cursor: pointer; border: 0; border-radius: 10px;
        background: var(--surface); padding: 12px 14px; min-height: 44px; transition: transform .12s ease; }
.tile:hover { transform: translateY(-1px); }
.tile[aria-pressed="true"] { outline: 3px solid var(--band-ink); outline-offset: 2px; }
.tile:focus-visible { outline: 3px dashed var(--band-ink); outline-offset: 2px; }
.t-label { display: flex; gap: 6px; align-items: center; font-size: 13px; color: var(--ink-2); }
.t-value { display: block; font-size: 30px; font-weight: 650; line-height: 1.15; margin-top: 2px; }
.t-note { display: block; font-size: 12px; color: var(--ink-2); min-height: 1.4em; }

/* status icon: colour + glyph + accessible word */
.ic { display: inline-flex; align-items: center; justify-content: center; flex: none; width: 18px; height: 18px;
      border-radius: 50%; font-size: 11px; font-weight: 700; line-height: 1; color: #fff; }
.ic.good { background: var(--good); } .ic.warning { background: var(--warning); color: #0b0b0b; }
.ic.critical { background: var(--critical); } .ic.unknown { background: var(--unknown); }

main { padding: 20px max(4vw, 16px) 40px; }
.controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 16px; }
.controls input, .controls select { font: inherit; font-size: 16px; color: var(--ink); background: var(--surface);
  border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px; min-height: 44px; }
.controls input { flex: 1 1 240px; max-width: 420px; }
.controls input:focus-visible, .controls select:focus-visible, .link:focus-visible, summary:focus-visible
  { outline: 2px solid var(--accent); outline-offset: 2px; }
.showing { margin-left: auto; color: var(--ink-2); font-size: 14px; display: flex; gap: 10px; align-items: center; }
.link { font: inherit; font-size: 14px; color: var(--accent); background: none; border: 0; padding: 8px 4px; cursor: pointer; text-decoration: underline; }

/* board of logger windows */
.board { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 340px), 1fr)); gap: 14px; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
        display: flex; flex-direction: column; box-shadow: var(--shadow); --tint: var(--tint-good); }
.card.lvl-critical { --tint: var(--tint-critical); } .card.lvl-warning { --tint: var(--tint-warning); }
.card.lvl-unknown { --tint: var(--tint-unknown); }
.card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px;
             padding: 12px 14px 11px; background: var(--tint); border-bottom: 1px solid var(--hair); }
.card h3 { margin: 0; font-size: 19px; line-height: 1.2; font-weight: 700; }
.site { margin: 2px 0 0; font-size: 14px; }
.notes { margin: 2px 0 0; font-size: 13px; color: var(--ink-2); }
.tag { display: inline-block; font-size: 11.5px; font-weight: 500; color: var(--ink-2); border: 1px solid var(--border);
       border-radius: 4px; padding: 0 5px; margin-left: 6px; vertical-align: 2px; }
.pill { display: inline-flex; gap: 6px; align-items: center; flex: none; font-size: 12.5px; font-weight: 600; white-space: nowrap;
        background: var(--surface); border: 1px solid var(--border); border-radius: 999px; padding: 3px 10px 3px 4px; }
.checks { list-style: none; margin: 0; padding: 4px 14px; }
.checks li { display: grid; grid-template-columns: 18px 84px minmax(0, 1fr); gap: 8px; padding: 9px 0; border-top: 1px solid var(--hair); }
.checks li:first-child { border-top: 0; }
.cap { color: var(--ink-2); font-size: 13px; padding-top: 1px; }
.lab { font-weight: 600; }
.det { display: block; color: var(--ink-2); font-size: 13px; overflow-wrap: anywhere; }
.meter { height: 8px; border-radius: 4px; margin: 6px 0 3px; max-width: 240px; background: var(--hair); }
.meter > span { display: block; height: 100%; border-radius: 4px; }
.meter.good { background: var(--track-good); } .meter.good > span { background: var(--good); }
.meter.warning { background: var(--track-warning); } .meter.warning > span { background: var(--warning); }
.meter.critical { background: var(--track-critical); } .meter.critical > span { background: var(--critical); }
.more { margin-top: auto; border-top: 1px solid var(--hair); padding: 4px 14px 10px; }
.more summary { cursor: pointer; color: var(--accent); font-size: 14px; font-weight: 600; padding: 8px 0; }
.facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 3px 12px; margin: 10px 0 0; font-size: 13px; }
.facts dt { color: var(--ink-2); } .facts dd { margin: 0; overflow-wrap: anywhere; }
table.cal { border-collapse: collapse; margin-top: 6px; font-size: 13px; font-variant-numeric: tabular-nums; width: 100%; }
table.cal th, table.cal td { padding: 4px 8px 4px 0; text-align: left; white-space: nowrap; }
table.cal th { color: var(--ink-2); font-weight: 600; }
table.cal td:last-child, table.cal th:last-child { text-align: right; padding-right: 0; }
.errors { margin: 8px 0 0; padding-left: 18px; font-size: 13px; color: var(--ink-2); }
.empty { padding: 28px; text-align: center; color: var(--ink-2); background: var(--raised); border-radius: 12px; }

/* site-visit planner */
.section { margin-top: 40px; }
.section h2 { margin: 0 0 4px; font-size: 22px; line-height: 1.2; }
.section .lede { margin: 0 0 12px; color: var(--ink-2); max-width: 70ch; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 13px; color: var(--ink-2); margin-bottom: 8px; }
.legend span { display: inline-flex; gap: 6px; align-items: center; }
.sw { width: 14px; height: 14px; display: inline-block; }
.sw.dot { border-radius: 50%; background: var(--ink-2); width: 12px; height: 12px; }
.sw.dia { background: var(--ink-2); width: 10px; height: 10px; transform: rotate(45deg); }
.sw.zone { background: var(--accent); opacity: .18; border-radius: 2px; }
.sw.late { background: var(--critical); opacity: .16; border-radius: 2px; }
.sw.now { width: 3px; background: var(--accent); }
.fig { position: relative; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 10px 12px 6px; }
#planner-svg { display: block; width: 100%; height: 120px; overflow: visible; }
#planner-svg text { fill: var(--ink-2); font-size: 12px; font-family: inherit; }
#planner-svg .lane-label { fill: var(--ink); font-weight: 600; font-size: 13px; }
#planner-svg .zone { fill: var(--accent); opacity: .08; }
#planner-svg .late { fill: var(--critical); opacity: .07; }
#planner-svg .grid { stroke: var(--hair); stroke-width: 1; }
#planner-svg .lane-rule { stroke: var(--hair); stroke-width: 1; stroke-dasharray: 2 3; }
#planner-svg .today { stroke: var(--accent); stroke-width: 2; }
#planner-svg .today-label { fill: var(--accent); font-weight: 600; }
#planner-svg .m { stroke: var(--surface); stroke-width: 2; }
#planner-svg .m.good { fill: var(--good); } #planner-svg .m.warning { fill: var(--warning); }
#planner-svg .m.critical { fill: var(--critical); } #planner-svg .m.unknown { fill: var(--unknown); }
#planner-svg .hit { fill: transparent; cursor: pointer; }
#planner-svg g[data-tip]:hover .m { stroke: var(--ink); }
.tip { position: absolute; z-index: 5; pointer-events: none; max-width: 280px; padding: 8px 10px; border-radius: 8px;
       background: var(--ink); color: var(--page); font-size: 13px; line-height: 1.35; box-shadow: 0 6px 20px rgba(0,0,0,.18); }
.tip strong { display: block; margin-bottom: 2px; }
.fig-note { margin: 6px 0 0; font-size: 12.5px; color: var(--ink-2); }
table.visits { width: 100%; border-collapse: collapse; margin-top: 18px; font-size: 14px; background: var(--surface);
               border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
.visits caption { text-align: left; font-weight: 600; font-size: 16px; padding: 0 0 8px; }
.visits th { text-align: left; color: var(--ink-2); font-weight: 600; font-size: 12.5px; padding: 10px 12px; border-bottom: 1px solid var(--hair); background: var(--raised); }
.visits td { padding: 10px 12px; border-bottom: 1px solid var(--hair); vertical-align: top; }
.visits tr:last-child td { border-bottom: 0; }
.visits .nowrap { white-space: nowrap; font-variant-numeric: tabular-nums; }
.what { display: flex; gap: 6px; align-items: flex-start; font-weight: 600; }
footer { margin-top: 32px; padding-top: 14px; border-top: 1px solid var(--hair); color: var(--ink-2); font-size: 13px; max-width: 90ch; }
footer p { margin: 0 0 6px; }

@media (max-width: 600px) {
  .showing { margin-left: 0; width: 100%; }
  .checks li { grid-template-columns: 18px 72px minmax(0, 1fr); }
  .visits thead { display: none; }
  .visits tr { display: grid; padding: 8px 0; border-bottom: 1px solid var(--hair); }
  .visits td { display: flow-root; border: 0; padding: 3px 12px 3px 7.5em; }
  .visits td::before { content: attr(data-l); float: left; width: 6.5em; margin-left: -6.5em; color: var(--ink-2); font-size: 12.5px; }
}
@media (prefers-reduced-motion: reduce) { .tile { transition: none; } .tile:hover { transform: none; } }
@media print {
  .band { background: #fff; color: #000; } .band .name, .band .meta { color: #333; }
  .controls, .fig, .legend { display: none; } .card { break-inside: avoid; box-shadow: none; }
}
"""

SCRIPT = r"""
{
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const DATA = JSON.parse($('#viz-data').textContent);
  const KEY = 'logger-health-view';
  const esc = v => String(v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const bad = v => v === 'warning' || v === 'critical';
  const FILTERS = {
    all: () => true,
    action: d => d.overall === 'critical',
    offline: d => d.online === 'critical',
    storing: d => d.storing === 'critical',
    disk: d => bad(d.disk),
    cal: d => bad(d.cal),
  };
  const num = (v, big) => (v === undefined || v === '' ? big : Number(v));
  const SORTS = {
    status: (a, b) => a.dataset.order - b.dataset.order,
    id: (a, b) => a.dataset.id.localeCompare(b.dataset.id, undefined, { numeric: true }),
    disk: (a, b) => num(a.dataset.days, 1e9) - num(b.dataset.days, 1e9) || a.dataset.order - b.dataset.order,
    cal: (a, b) => num(a.dataset.nextcal, 1e9) - num(b.dataset.nextcal, 1e9) || a.dataset.order - b.dataset.order,
  };

  // Remember the view across the automatic page refresh (this browser tab only).
  const state = { filter: 'all', q: '', sort: 'status' };
  try { Object.assign(state, JSON.parse(sessionStorage.getItem(KEY) || '{}')); } catch (e) { /* storage unavailable */ }
  if (!FILTERS[state.filter]) state.filter = 'all';
  if (!SORTS[state.sort]) state.sort = 'status';

  const board = $('#board');
  const cards = $$('.card', board);
  const search = $('#q');
  const sortSel = $('#sort');
  search.value = state.q;
  sortSel.value = state.sort;

  // ---------------------------------------------------------------- planner chart
  const svg = $('#planner-svg');
  const fig = $('#planner');
  const tip = $('#tip');
  const byId = new Map(DATA.loggers.map(l => [l.id, l]));
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const [ty, tm, td] = DATA.today.split('-').map(Number);
  const today = new Date(ty, tm - 1, td);
  const daysFrom = dt => Math.round((dt - today) / 86400000);
  let planOrder = DATA.loggers.map(l => l.id);
  let tips = [];

  function draw() {
    const W = svg.clientWidth;
    if (!W) return;
    const narrow = W < 560;
    const labelW = narrow ? 66 : 104, gutter = narrow ? 34 : 70, right = 10, top = 30, lane = 36;
    const rows = planOrder.map(id => byId.get(id)).filter(Boolean);
    const H = top + Math.max(rows.length, 1) * lane + 4;
    const bottom = H - 4;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.style.height = H + 'px';
    const x0 = labelW + gutter, x1 = W - right, span = DATA.windowDays;
    const x = d => x0 + (x1 - x0) * d / span;
    let s = '';
    s += `<rect class="zone" x="${x(0)}" y="${top - 6}" width="${x(DATA.warnDays) - x(0)}" height="${bottom - top + 6}"/>`;
    s += `<rect class="late" x="${labelW}" y="${top - 6}" width="${gutter - 8}" height="${bottom - top + 6}"/>`;
    s += `<text x="${labelW + (gutter - 8) / 2}" y="${top - 12}" text-anchor="middle">${narrow ? 'Late' : 'Overdue'}</text>`;
    const step = narrow ? 3 : W < 900 ? 2 : 1;
    for (let m = 1; m <= 13; m++) {
      const dt = new Date(today.getFullYear(), today.getMonth() + m, 1);
      const d = daysFrom(dt);
      if (d > span) break;
      s += `<line class="grid" x1="${x(d)}" x2="${x(d)}" y1="${top - 6}" y2="${bottom}"/>`;
      const farFromToday = x(d) - x(0) > (narrow ? 30 : 44);
      if ((m - 1) % step === 0 && farFromToday && x(d) + 34 < W) {
        const yr = dt.getMonth() === 0 ? ' ' + String(dt.getFullYear()).slice(2) : '';
        s += `<text x="${x(d) + 4}" y="${top - 12}">${MONTHS[dt.getMonth()]}${yr}</text>`;
      }
    }
    tips = [];
    rows.forEach((l, i) => {
      const cy = top + i * lane + lane / 2;
      if (i) s += `<line class="lane-rule" x1="0" x2="${x1}" y1="${top + i * lane}" y2="${top + i * lane}"/>`;
      const name = narrow && l.id.length > 8 ? l.id.slice(0, 7) + '…' : l.id;
      s += `<text class="lane-label" x="0" y="${cy + 4}">${esc(name)}</text>`;
      const late = l.items.filter(it => it.days < 0);
      let k = 0;
      for (const it of l.items) {
        let cx;
        if (it.days < 0) {
          cx = labelW + (gutter - 8) / 2 + (k++ - (late.length - 1) / 2) * 12;
        } else if (it.days <= span) {
          cx = x(it.days);
        } else continue;
        const i2 = tips.push({ ...it, logger: l.id, site: l.site }) - 1;
        const mark = it.kind === 'disk'
          ? `<path class="m ${esc(it.level)}" d="M${cx} ${cy - 8}L${cx + 8} ${cy}L${cx} ${cy + 8}L${cx - 8} ${cy}Z"/>`
          : `<circle class="m ${esc(it.level)}" cx="${cx}" cy="${cy}" r="6.5"/>`;
        s += `<g data-tip="${i2}">${mark}<circle class="hit" cx="${cx}" cy="${cy}" r="14"/></g>`;
      }
    });
    s += `<line class="today" x1="${x(0)}" x2="${x(0)}" y1="${top - 6}" y2="${bottom}"/>`;
    s += `<text class="today-label" x="${x(0) + 4}" y="${top - 12}">Today</text>`;
    if (!rows.length) s += `<text x="${W / 2}" y="${top + 22}" text-anchor="middle">No loggers match the current filter</text>`;
    svg.innerHTML = s;
  }

  function showTip(e) {
    const g = e.target.closest && e.target.closest('[data-tip]');
    if (!g) { tip.hidden = true; return; }
    const it = tips[Number(g.dataset.tip)];
    tip.replaceChildren();
    const head = document.createElement('strong');
    head.textContent = `${it.logger} · ${it.label}`;
    tip.append(head);
    for (const line of [it.site, it.when, it.detail]) {
      if (!line) continue;
      const d = document.createElement('div');
      d.textContent = line;
      tip.append(d);
    }
    tip.hidden = false;
    const r = fig.getBoundingClientRect();
    let left = e.clientX - r.left + 14;
    let topPx = e.clientY - r.top + 14;
    if (left + tip.offsetWidth > r.width - 6) left = e.clientX - r.left - tip.offsetWidth - 14;
    if (topPx + tip.offsetHeight > r.height - 6) topPx = e.clientY - r.top - tip.offsetHeight - 10;
    tip.style.left = Math.max(6, left) + 'px';
    tip.style.top = Math.max(6, topPx) + 'px';
  }
  svg.addEventListener('pointermove', showTip);
  svg.addEventListener('pointerdown', showTip);
  svg.addEventListener('pointerleave', () => { tip.hidden = true; });
  const resize = new ResizeObserver(() => draw());
  resize.observe(svg);

  // ---------------------------------------------------------------- filters, search, sort
  function apply() {
    const f = FILTERS[state.filter];
    const q = state.q.trim().toLowerCase();
    const shown = [];
    cards.sort(SORTS[state.sort]);
    for (const c of cards) {
      const ok = f(c.dataset) && (!q || c.dataset.search.includes(q));
      c.hidden = !ok;
      board.appendChild(c);
      if (ok) shown.push(c.dataset.id);
    }
    for (const b of $$('.tile')) b.setAttribute('aria-pressed', String(b.dataset.filter === state.filter));
    $('#showing').textContent = shown.length === cards.length
      ? `Showing all ${cards.length} loggers` : `Showing ${shown.length} of ${cards.length} loggers`;
    $('#clear').hidden = state.filter === 'all' && !q;
    $('#empty').hidden = shown.length > 0;
    const visible = new Set(shown);
    let rowCount = 0;
    for (const r of $$('#visits tbody tr')) {
      r.hidden = !visible.has(r.dataset.id);
      if (!r.hidden) rowCount++;
    }
    $('#visits').hidden = rowCount === 0;
    $('#visits-empty').hidden = rowCount > 0;
    planOrder = shown;
    draw();
    try { sessionStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* storage unavailable */ }
  }

  for (const b of $$('.tile')) {
    b.addEventListener('click', () => {
      const f = b.dataset.filter;
      state.filter = state.filter === f && f !== 'all' ? 'all' : f;
      apply();
    });
  }
  search.addEventListener('input', () => { state.q = search.value; apply(); });
  sortSel.addEventListener('change', () => { state.sort = sortSel.value; apply(); });
  const reset = () => { state.filter = 'all'; state.q = ''; search.value = ''; apply(); };
  $('#clear').addEventListener('click', reset);
  $('#show-all').addEventListener('click', reset);
  apply();
}
"""


# --------------------------------------------------------------------------- small pieces


def _icon(level: str) -> str:
    return f'<span class="ic {level}" role="img" aria-label="{WORD[level]}">{ICON[level]}</span>'


def _when(days: int, projected: bool = False) -> str:
    if days < 0:
        return f"{-days} day{'s' if days != -1 else ''} overdue"
    if days == 0:
        return "today"
    prefix = "in ~" if projected else "in "
    return f"{prefix}{days} day{'s' if days != 1 else ''}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _check_row(caption: str, check, extra: str = "") -> str:
    detail = f'<span class="det">{escape(check.detail)}</span>' if check.detail else ""
    return (
        f"<li>{_icon(check.level)}<span class=\"cap\">{caption}</span>"
        f'<div><span class="lab">{escape(check.label)}</span>{extra}{detail}</div></li>'
    )


def _meter(h: LoggerHealth) -> str:
    if h.disk_used_fraction is None:
        return ""
    pct = max(0.0, min(1.0, h.disk_used_fraction)) * 100
    return (
        f'<div class="meter {h.disk.level}" role="img" aria-label="{pct:.0f}% of disk used">'
        f'<span style="width:{pct:.1f}%"></span></div>'
    )


def _details(h: LoggerHealth) -> str:
    parts = []
    if h.cal_rows:
        rows = "".join(
            f"<tr><td>{_icon(r.level)}</td><td>{escape(r.channel or '-')}</td><td>{escape(r.equipment)}</td>"
            f"<td>{r.due:%d/%m/%y}</td><td>{str(-r.days_left) + ' late' if r.days_left < 0 else r.days_left}</td></tr>"
            for r in h.cal_rows
        )
        parts.append(
            '<table class="cal"><thead><tr><th><span class="sr">Status</span></th><th>Channel</th><th>Equipment</th>'
            f"<th>Due</th><th>Days</th></tr></thead><tbody>{rows}</tbody></table>"
        )
    if h.info:
        facts = "".join(f"<dt>{escape(k)}</dt><dd>{escape(str(v))}</dd>" for k, v in h.info.items())
        parts.append(f'<dl class="facts">{facts}</dl>')
    if h.agent_errors:
        items = "".join(f"<li>{escape(e)}</li>" for e in h.agent_errors)
        parts.append(f'<p class="det" style="margin-top:10px">The agent reported:</p><ul class="errors">{items}</ul>')
    if not parts:
        return ""
    label = f"{_plural(len(h.cal_rows), 'channel')} and details" if h.cal_rows else "Details"
    return f'<details class="more"><summary>{label}</summary>{"".join(parts)}</details>'


def _card(h: LoggerHealth, order: int) -> str:
    search = " ".join([h.logger_id, h.site, h.notes]).lower()
    days = f"{h.disk_days_left:.1f}" if h.disk_days_left is not None else ""
    next_cal = str(min(r.days_left for r in h.cal_rows)) if h.cal_rows else ""
    attrs = (
        f'data-id="{escape(h.logger_id)}" data-search="{escape(search)}" data-order="{order}" '
        f'data-overall="{h.overall}" data-online="{h.online.level}" data-storing="{h.storing.level}" '
        f'data-disk="{h.disk.level}" data-cal="{h.calibration.level}" data-days="{days}" data-nextcal="{next_cal}"'
    )
    tag = '<span class="tag">not in register</span>' if not h.in_register else ""
    site = f'<p class="site">{escape(h.site)}</p>' if h.site else ""
    notes = f'<p class="notes">{escape(h.notes)}</p>' if h.notes else ""
    return (
        f'<article class="card lvl-{h.overall}" {attrs}>'
        f'<header class="card-head"><div><h3>{escape(h.logger_id)}{tag}</h3>{site}{notes}</div>'
        f'<span class="pill">{_icon(h.overall)}{PILL[h.overall]}</span></header>'
        '<ul class="checks">'
        + _check_row("Logger", h.online)
        + _check_row("Dewesoft", h.storing)
        + _check_row("Disk", h.disk, _meter(h))
        + _check_row("Calibration", h.calibration)
        + "</ul>"
        + _details(h)
        + "</article>"
    )


# --------------------------------------------------------------------------- planner data


def planner_items(h: LoggerHealth, today: date) -> list:
    """Calibration due dates (one per equipment + date) and the projected disk-full date."""
    groups: "OrderedDict[tuple, list]" = OrderedDict()
    for r in h.cal_rows:
        groups.setdefault((r.equipment, r.due, r.days_left, r.level), []).append(r.channel)
    items = []
    for (equipment, due, days_left, level), channels in groups.items():
        named = [c for c in channels if c]
        detail = f"Channels: {', '.join(named)}" if named else _plural(len(channels), "channel")
        items.append(
            {
                "kind": "cal",
                "days": days_left,
                "date": due.isoformat(),
                "label": f"{equipment} calibration",
                "when": f"Due {due:%d/%m/%y} · {_when(days_left)}",
                "detail": detail,
                "level": level,
            }
        )
    if h.disk_days_left is not None and h.disk_free_bytes is not None:
        days = int(h.disk_days_left)
        full = today + timedelta(days=days)
        per_day = h.disk_free_bytes / h.disk_days_left if h.disk_days_left > 0 else 0
        items.append(
            {
                "kind": "disk",
                "days": days,
                "date": full.isoformat(),
                "label": "Disk full (projected)",
                "when": f"Around {full:%d/%m/%y} · {_when(days, projected=True)}",
                "detail": f"{gb(h.disk_free_bytes)} free, using ~{gb(per_day)} a day",
                "level": h.disk.level,
            }
        )
    return sorted(items, key=lambda i: i["days"])


def _visits_table(loggers: list, plans: dict, t: Thresholds) -> str:
    rows = []
    for h in loggers:
        for it in plans[h.logger_id]:
            if it["days"] <= t.cal_warning_days:
                rows.append((it["days"], h, it))
    rows.sort(key=lambda r: (r[0], r[1].logger_id))
    body = "".join(
        f'<tr data-id="{escape(h.logger_id)}">'
        f'<td data-l="Due" class="nowrap">{datetime.fromisoformat(it["date"]):%d/%m/%y}</td>'
        f'<td data-l="When" class="nowrap">{escape(_when(it["days"], projected=it["kind"] == "disk"))}</td>'
        f'<td data-l="Logger"><strong>{escape(h.logger_id)}</strong></td>'
        f'<td data-l="Site">{escape(h.site)}</td>'
        f'<td data-l="What"><span class="what">{_icon(it["level"])}<span>{escape(it["label"])}</span></span></td>'
        f'<td data-l="Detail">{escape(it["detail"])}</td></tr>'
        for _, h, it in rows
    )
    table = (
        f'<table class="visits" id="visits"{" hidden" if not rows else ""}>'
        f"<caption>Due in the next {t.cal_warning_days} days, or overdue</caption>"
        "<thead><tr><th>Due</th><th>When</th><th>Logger</th><th>Site</th><th>What</th><th>Detail</th></tr></thead>"
        f"<tbody>{body}</tbody></table>"
    )
    empty = (
        f'<p class="empty" id="visits-empty"{" hidden" if rows else ""}>'
        f"Nothing due in the next {t.cal_warning_days} days for the loggers shown.</p>"
    )
    return table + empty


# --------------------------------------------------------------------------- page


def headline(loggers: list) -> str:
    """The finding, as the page title."""
    n = len(loggers)
    critical = sum(h.overall == CRITICAL for h in loggers)
    attention = sum(h.overall in (WARNING, UNKNOWN) for h in loggers)
    if not n:
        return "No loggers found"
    if critical:
        return f"{critical} of {_plural(n, 'logger')} need{'s' if critical == 1 else ''} action"
    if attention:
        return f"No faults · {_plural(attention, 'logger')} to check soon"
    return f"All {_plural(n, 'logger')} healthy"


def _tile(key: str, label: str, value: int, level: Optional[str], note: str = "") -> str:
    icon = _icon(level) if level else ""
    return (
        f'<button type="button" class="tile" data-filter="{key}" aria-pressed="{"true" if key == "all" else "false"}">'
        f'<span class="t-label">{icon}<span>{escape(label)}</span></span>'
        f'<span class="t-value">{value}</span><span class="t-note">{escape(note)}</span></button>'
    )


def _json_for_script(data) -> str:
    """JSON that is safe inside <script>: no '<', '>' or '&' can break out of the tag."""
    text = json.dumps(data, ensure_ascii=False)
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def render(
    loggers: list,
    generated: datetime,
    t: Thresholds,
    refresh_seconds: Optional[int] = None,
    note: str = "",
) -> str:
    today = generated.astimezone().date()
    n = len(loggers)
    online = sum(h.online.level == GOOD for h in loggers)
    no_report = sum(h.online.level == UNKNOWN for h in loggers)
    action = sum(h.overall == CRITICAL for h in loggers)
    offline = sum(h.online.level == CRITICAL for h in loggers)
    not_storing = sum(h.storing.level == CRITICAL for h in loggers)
    low_disk = sum(h.disk.level in (WARNING, CRITICAL) for h in loggers)
    disk_critical = sum(h.disk.level == CRITICAL for h in loggers)
    cal_due = sum(h.calibration.level in (WARNING, CRITICAL) for h in loggers)
    cal_overdue = sum(h.calibration.level == CRITICAL for h in loggers)

    def lvl(count: int, bad: str = CRITICAL) -> str:
        return bad if count else GOOD

    all_note = f"{online} online" + (f" · {no_report} no report yet" if no_report else "")
    tiles = "".join(
        [
            _tile("all", "All loggers", n, None, all_note),
            _tile("action", "Needs action", action, lvl(action), "red on any check" if action else "none"),
            _tile("offline", "Offline", offline, lvl(offline)),
            _tile("storing", "Not storing", not_storing, lvl(not_storing)),
            _tile("disk", "Low disk space", low_disk, lvl(low_disk, CRITICAL if disk_critical else WARNING),
                  f"{disk_critical} critical" if disk_critical else ""),
            _tile("cal", f"Calibration ≤ {t.cal_warning_days} days", cal_due,
                  lvl(cal_due, CRITICAL if cal_overdue else WARNING), f"{cal_overdue} overdue" if cal_overdue else ""),
        ]
    )

    cards = "".join(_card(h, i) for i, h in enumerate(loggers))
    plans = {h.logger_id: planner_items(h, today) for h in loggers}
    data = {
        "today": today.isoformat(),
        "warnDays": t.cal_warning_days,
        "windowDays": PLANNER_DAYS,
        "loggers": [{"id": h.logger_id, "site": h.site, "level": h.overall, "items": plans[h.logger_id]} for h in loggers],
    }

    refresh = f'<meta http-equiv="refresh" content="{int(refresh_seconds)}">' if refresh_seconds else ""
    refresh_note = f" · refreshes every {max(1, int(refresh_seconds) // 60)} min" if refresh_seconds else ""
    stamp = generated.astimezone().strftime("%a %d %b %Y, %H:%M")
    note_html = f'<p class="meta">{escape(note)}</p>' if note else ""

    return f"""<!DOCTYPE html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{refresh}
<title>Data logger health</title>
<style>{CSS}
.sr {{ position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }}
</style>
</head>
<body>
<header class="band">
  <div class="wrap">
    <p class="name">Data logger health</p>
    <h1>{escape(headline(loggers))}</h1>
    <p class="meta">Updated {stamp}{refresh_note}</p>
    {note_html}
    <div class="tiles" role="group" aria-label="Filter loggers">{tiles}</div>
  </div>
</header>
<main class="wrap">
  <div class="controls">
    <label class="sr" for="q">Search loggers</label>
    <input id="q" type="search" placeholder="Search logger or site" autocomplete="off">
    <label class="sr" for="sort">Sort loggers</label>
    <select id="sort">
      <option value="status">Sort: worst first</option>
      <option value="id">Sort: logger ID</option>
      <option value="disk">Sort: fewest disk days left</option>
      <option value="cal">Sort: next calibration due</option>
    </select>
    <div class="showing"><span id="showing" aria-live="polite">Showing all {n} loggers</span>
      <button type="button" class="link" id="clear" hidden>Clear filter</button></div>
  </div>
  <section class="board" id="board" aria-label="Loggers">{cards}</section>
  <p class="empty" id="empty" hidden>No loggers match. <button type="button" class="link" id="show-all">Show all</button></p>

  <section class="section" aria-labelledby="plan-h">
    <h2 id="plan-h">When do we need to be on site?</h2>
    <p class="lede">Calibration due dates and the date each disk is projected to fill, over the next 12 months.
      Visits that fall close together on the same row can be combined.</p>
    <div class="legend">
      <span><i class="sw dot"></i>Calibration due</span>
      <span><i class="sw dia"></i>Disk full (projected)</span>
      <span><i class="sw zone"></i>Next {t.cal_warning_days} days</span>
      <span><i class="sw late"></i>Overdue</span>
      <span><i class="sw now"></i>Today</span>
      <span>Colour = status ({_icon(GOOD)} {_icon(WARNING)} {_icon(CRITICAL)})</span>
    </div>
    <div class="fig" id="planner">
      <svg id="planner-svg" role="img" aria-label="Timeline of calibration due dates and projected disk-full dates per logger. The same items are listed in the table below."></svg>
      <div class="tip" id="tip" hidden></div>
      <noscript><p class="fig-note">The timeline needs JavaScript. Everything due soon is in the table below.</p></noscript>
    </div>
    <p class="fig-note">Point at a marker for details. Items more than 12 months away are not drawn.</p>
    {_visits_table(loggers, plans, t)}
  </section>

  <footer>
    <p><strong>How each check works.</strong> Online: a report arrived in the last {t.offline_after_minutes:.0f} min.
      Dewesoft: running, and its data file grew in the last few checks.
      Disk: amber below {t.disk_warning_pct:.0f}% free or {t.disk_warning_days:.0f} days left, red below {t.disk_critical_pct:.0f}% or {t.disk_critical_days:.0f} days.
      Calibration: read from channel descriptions written as "Equipment _ DD/MM/YY"; amber within {t.cal_warning_days} days, red when overdue.</p>
    <p>Grey means unknown, never OK.</p>
  </footer>
</main>
<script type="application/json" id="viz-data">{_json_for_script(data)}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""
