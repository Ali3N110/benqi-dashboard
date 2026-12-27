/* BENQI on Avalanche. No framework; uPlot for charts. Chart definitions live in charts.js. All dates are UTC days. */
(function () {
  'use strict';
  const D = {}, CHARTS = window.CHARTS, charts = new Map(), S = { range: 365, tab: 'overview', unit: { staking: 'avax', lending: 'usd' } };
  const Q = new URLSearchParams(location.search), EAGER = Q.get('render') === 'all';
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const DAY = 86400, SCAN = 'https://snowtrace.io/', TABS = ['overview', 'staking', 'lending', 'qi', 'method'];

  // ------------------------------------------------------------------ formatting
  const cmp = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 2 });
  const int = new Intl.NumberFormat('en', { maximumFractionDigits: 0 });
  const num = v => { const a = Math.abs(v); return a === 0 ? '0' : a < 1 ? String(+v.toPrecision(2)) : a < 1000 ? String(Math.round(v * 100) / 100) : cmp.format(v); };
  function fmt(v, unit) {
    if (v == null || !isFinite(v)) return 'n/a';
    switch (unit) {
      case 'usd': return (v < 0 ? '-$' : '$') + num(Math.abs(v));
      case 'avax': return num(v) + ' AVAX';
      case 'savax': return num(v) + ' sAVAX';
      case 'qi': return num(v) + ' QI';
      case 'pct': return v.toFixed(2) + '%';
      case 'rate': return v.toFixed(4);
      case 'idx': return v.toFixed(1);
      case 'days': return v.toFixed(1) + (Math.abs(v - 1) < 0.05 ? ' day' : ' days');
      case 'count': return Math.abs(v) < 10000 ? int.format(v) : cmp.format(v);
      default: return num(v);
    }
  }
  const axisFmt = (v, unit) => unit === 'pct' ? +v.toFixed(2) + '%' : unit === 'rate' ? v.toFixed(3) : unit === 'idx' || unit === 'days' ? String(+v.toFixed(1)) : ['avax', 'savax', 'qi', 'token'].includes(unit) ? num(v) : fmt(v, unit);
  const signed = (v, f) => (v > 0 ? '+' : v < 0 ? '-' : '') + f(Math.abs(v));
  const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const short = a => a.slice(0, 6) + '...' + a.slice(-4);
  const link = (a, kind = 'address', text) => `<a class="mono" href="${SCAN}${kind}/${esc(a)}" target="_blank" rel="noopener" title="${esc(a)}">${esc(text || short(a))}</a>`;
  const tsOf = d => Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, +d.slice(8, 10)) / 1000;
  const dOf = ts => new Date(ts * 1000).toISOString().slice(0, 10);
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const nice = d => `${MON[+d.slice(5, 7) - 1]} ${+d.slice(8, 10)}, ${d.slice(0, 4)}`;
  const when = ts => new Date(ts * 1000).toISOString().slice(0, 16).replace('T', ' ');
  const p1 = v => v == null ? '' : v.toFixed(1) + '%', p2 = v => v == null ? '' : v.toFixed(2) + '%';
  const ONE = '<span class="tag" title="This figure comes from one source and has no independent second check">one source</span>';

  // ------------------------------------------------------------------ data
  const cache = {};
  function load(name) {
    if (!cache[name]) cache[name] = fetch('data/' + name + '.json', { cache: 'no-cache' }).then(r => {
      if (!r.ok) throw new Error(name + ': HTTP ' + r.status);
      return r.json();
    }).then(j => (D[name] = j));
    return cache[name];
  }
  let px = null;
  const price = d => { if (!px) { px = {}; D.staking.dates.forEach((x, i) => { px[x] = D.staking.price[i]; }); } return px[d]; };
  const tabOf = id => charts.get(id).card.closest('.tab').id;
  function unitOf(id) {
    const c = CHARTS[id], v = c.views[charts.get(id).view], t = tabOf(id);
    return c.fx ? S.unit[t] || c.fx : v.unit || c.unit;
  }
  function weeks(x, ser, total) {                                 // sums of complete ISO weeks, Monday to Sunday
    const at = [];
    for (let i = 0; i + 6 < x.length; i++) if (new Date(tsOf(x[i]) * 1000).getUTCDay() === 1) { at.push(i); i += 6; }
    const sum = y => at.map(i => { const w = y.slice(i, i + 7); return w.some(v => v == null) ? null : w.reduce((a, b) => a + b, 0); });
    ser.forEach(s => { s.y = sum(s.y); }); if (total) total.y = sum(total.y);
    return at.map(i => x[i]);
  }
  function frame(id) {
    const c = CHARTS[id], r = charts.get(id), f = D[c.file], view = c.views[r.view], path = view.path || c.path;
    const block = c.select ? f[r.pick] : path ? f[path] : f;
    if (!block || !block.dates) throw new Error(`${c.file}.json has no data block for ${id}`);
    const col = k => { if (!(k in block)) throw new Error(`column '${k}' missing in ${c.file}.json`); return block[k]; };
    const last = D.meta.last_complete_day, span = path === 'monthly' ? Math.max(S.range, 183) : S.range;      // a month needs months around it
    const from = S.range && !c.norange ? dOf(tsOf(last) - (span - (view.index ? 0 : 1)) * DAY) : '';
    let a = block.dates.findIndex(d => d >= from); if (a < 0) a = block.dates.length;
    let x = block.dates.slice(a), unit = unitOf(id);
    const conv = !c.fx || unit === c.fx ? null : unit === 'usd' ? (v, d) => v * price(d) : (v, d) => v / price(d);
    const get = k => { const y = col(k).slice(a); return conv ? y.map((v, i) => v == null ? v : conv(v, x[i])) : y; };
    let ser = view.series.map(([k, label, color]) => ({ label, color, y: get(k) }));
    let total = view.total ? { label: 'Total', y: get(view.total) } : null;
    if (ser.length > 1 && !view.index) { const live = ser.filter(s => s.y.some(v => v)); if (live.length) ser = live; }
    let b = 0; while (b < x.length && ser.every(s => s.y[b] == null || (s.y[b] === 0 && view.type === 'line'))) b++;
    let z = x.length; if (view.type === 'line') while (z > b && ser.every(s => s.y[z - 1] == null)) z--;       // end at the last real value
    x = x.slice(b, z); ser.forEach(s => { s.y = s.y.slice(b, z); }); if (total) total.y = total.y.slice(b, z);
    if (view.index) ser.forEach(s => { const z = s.y[0]; s.y = s.y.map(v => v == null ? null : v / z * 100); });
    const bars = view.type === 'bar' || view.type === 'sbar', monthly = path === 'monthly';
    let weekly = false;
    if (bars && !monthly && x.length > 200) { x = weeks(x, ser, total); weekly = true; }
    return { x, ser, total, view, unit, weekly, monthly, stacked: view.type === 'stack' || view.type === 'sbar', bars };
  }

  // ------------------------------------------------------------------ charts
  function xVal(u, splits, ai, space, incr) {
    return splits.map(ts => { const d = new Date(ts * 1000), m = d.getUTCMonth(); return incr < 28 * DAY ? `${MON[m]} ${d.getUTCDate()}` : m === 0 ? String(d.getUTCFullYear()) : MON[m]; });
  }
  function overlay(c, f) {
    return { hooks: { draw: u => {
      const ctx = u.ctx, { top, height, left, width } = u.bbox, p = devicePixelRatio || 1;
      ctx.save(); ctx.strokeStyle = ctx.fillStyle = css('--muted'); ctx.lineWidth = p; ctx.setLineDash([4 * p, 4 * p]); ctx.font = `${11 * p}px system-ui,sans-serif`; ctx.textAlign = 'left';
      if (c.ref) { const y = u.valToPos(c.ref[0], 'y', true); ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + width, y); ctx.stroke(); if (c.ref[1]) ctx.fillText(c.ref[1], left + 4 * p, y - 5 * p); }
      if (c.events && D.overview) {
        let row = 0, prev = -1e9; const names = [];
        D.overview.events.forEach(e => {
          const x = u.valToPos(tsOf(e.date), 'x', true); if (x < left || x > left + width) return;
          ctx.globalAlpha = 0.55; ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + height); ctx.stroke(); ctx.globalAlpha = 1;
          const w = ctx.measureText(e.name).width, tx = x - w - 5 * p > left ? x - w - 5 * p : x + 5 * p;
          row = tx < prev + 6 * p ? row + 1 : 0; prev = Math.max(tx + w, row ? prev : 0);
          names.push([e.name, tx, top + (12 + 14 * row) * p, w]);
        });
        names.forEach(([t, x, y, w]) => {                              // a plate behind each name keeps the dashed lines out of the text
          ctx.fillStyle = css('--panel'); ctx.fillRect(x - 2 * p, y - 10 * p, w + 4 * p, 13 * p); ctx.fillStyle = css('--muted'); ctx.fillText(t, x, y);
        });
      }
      ctx.restore();
    } } };
  }
  const label = (f, i) => f.monthly ? `${MON[+f.x[i].slice(5, 7) - 1]} ${f.x[i].slice(0, 4)}` : f.weekly ? `Week of ${nice(f.x[i])}` : nice(f.x[i]);
  function tooltip(f) {
    let el;
    return { hooks: {
      init: u => { el = document.createElement('div'); el.className = 'tip'; el.hidden = true; u.over.appendChild(el); u.over.addEventListener('mouseleave', () => { el.hidden = true; }); },
      setCursor: u => {
        const i = u.cursor.idx; if (i == null || u.cursor.left < 0) { el.hidden = true; return; }
        el.textContent = '';
        const add = (name, v, color) => {
          const row = document.createElement('div'), k = document.createElement('i'), b = document.createElement('b'), t = document.createElement('span');
          if (color) k.style.background = color; b.textContent = fmt(v, f.unit); t.textContent = name; row.append(k, b, t); el.append(row);
        };
        const h = document.createElement('div'); h.className = 'tip-d'; h.textContent = label(f, i); el.append(h);
        (f.stacked ? [...f.ser].reverse() : f.ser).forEach(s => add(s.label, s.y[i], css('--s' + s.color)));
        if (f.total) add(f.total.label, f.total.y[i]);
        el.hidden = false;
        const w = el.offsetWidth, W = u.over.clientWidth, x = u.cursor.left;
        el.style.left = Math.max(0, x + 14 + w > W ? x - w - 14 : x + 14) + 'px'; el.style.top = '4px';
      },
    } };
  }
  const height = c => (c.tall ? 60 : c.hero ? 24 : 0) + (window.innerWidth < 560 ? 210 : 240);
  function yRange(c) {
    return (u, mn, mx) => {
      if (mn == null) return [0, 1];
      if (c.ref) { mn = Math.min(mn, c.ref[0]); mx = Math.max(mx, c.ref[0]); }
      const top = c.events ? (window.innerWidth < 560 ? 0.45 : 0.26) : 0.08;                            // room for the event names above the line
      if (c.fit) { const g = mx - mn || Math.abs(mx) || 1; return [mn - g * 0.1, mx + g * (top + 0.02)]; }
      return [mn < 0 ? mn * 1.08 : 0, mx > 0 ? mx * (1 + top) : mn < 0 ? 0 : 1];
    };
  }
  function render(id) {
    const r = charts.get(id), c = CHARTS[id]; if (!r) return;
    if (r.u) { r.u.destroy(); r.u = null; }
    const f = frame(id), box = r.plot; box.textContent = ''; box.style.minHeight = height(c) + 'px';
    r.unit.textContent = `${UNIT[f.unit]}, ${f.monthly ? 'monthly' : f.weekly ? 'weekly' : 'daily'}`;
    if (!f.x.length) { box.innerHTML = '<p class="note nodata">No data in this range.</p>'; r.legend.textContent = r.latest.textContent = ''; return; }
    if (f.x.length === 1 && !f.bars) { box.style.minHeight = '0'; box.innerHTML = `<p class="note nodata">Daily record since ${nice(f.x[0])}. The line starts on the second day.</p>`; const h = f.total || f.ser[0]; r.latest.innerHTML = `<b>${esc(fmt(h.y[0], f.unit))}</b><span>${esc(h.label)}, ${label(f, 0)}</span>`; r.legend.textContent = ''; return; }
    const xs = f.x.map(tsOf), n = xs.length, muted = css('--muted'), grid = css('--grid'), panel = css('--panel');
    const series = [{}], data = [xs], bands = [], barPath = uPlot.paths.bars({ size: [0.72, 28], radius: 0 });
    if (f.stacked) {
      const acc = new Array(n).fill(0), cum = f.ser.map(s => s.y.map((v, i) => (acc[i] += v || 0)));
      for (let i = f.ser.length - 1; i >= 0; i--) {              // top layer first
        const col = css('--s' + f.ser[i].color);
        series.push(f.bars ? { stroke: panel, width: 1, fill: col, paths: barPath, points: { show: false } } : { stroke: panel, width: 1, fill: col + 'd9', points: { show: false } });
        data.push(cum[i]);
        if (!f.bars && i > 0) bands.push({ series: [series.length - 1, series.length] });
      }
    } else f.ser.forEach(s => {
      const col = css('--s' + s.color);
      series.push(f.bars ? { stroke: col, fill: col, width: 0, paths: barPath, points: { show: false } }
        : { stroke: col, width: 2, points: { show: n < 3 }, spanGaps: false });
      data.push(s.y);
    });
    const pad = f.bars && n > 1 ? (xs[1] - xs[0]) * 0.6 : 0;
    r.u = new uPlot({
      width: box.clientWidth || 600, height: height(c), tzDate: ts => uPlot.tzDate(new Date(ts * 1000), 'Etc/UTC'), series, bands, legend: { show: false },
      cursor: { drag: { x: false, y: false }, points: { size: 8, show: f.stacked || f.bars ? false : undefined }, y: false },
      scales: { x: { time: true, range: (u, a, b) => [a - pad, b + pad] }, y: { range: yRange(c) } },
      axes: [{ stroke: muted, grid: { show: false }, ticks: { stroke: grid }, size: 32, values: xVal },
        { stroke: muted, grid: { stroke: grid, width: 1 }, ticks: { show: false }, size: 58, values: (u, v) => v.map(y => y == null ? '' : axisFmt(y, f.unit)) }],
      plugins: [overlay(c, f), tooltip(f)],
    }, data, box);
    const last = n - 1, head = f.total || f.ser[0];
    r.latest.innerHTML = c.hero ? '' : `<b>${esc(fmt(head.y[last], f.unit))}</b><span>${esc(head.label)}, ${label(f, last)}</span>`;
    r.legend.textContent = '';
    if (f.ser.length > 1) (f.stacked ? [...f.ser].reverse() : f.ser).forEach(s => {
      const li = document.createElement('li'), k = document.createElement('i'); k.style.background = css('--s' + s.color); if (!f.stacked && !f.bars) k.className = 'ln';
      const v = document.createElement('b'); v.textContent = f.view.index ? signed(s.y[last] - 100, y => y.toFixed(1) + '%') : fmt(s.y[last], f.unit); li.append(k, s.label + ' ', v); r.legend.append(li);
    });
    box.setAttribute('aria-label', `${c.title}. ${f.x[0]} to ${f.x[last]}. Latest: ` + [...f.ser, ...(f.total ? [f.total] : [])].map(s => `${s.label} ${fmt(s.y[last], f.unit)}`).join(', '));
    if (r.table.open) dataTable(id);
  }
  function rowsOf(f) { return { head: [f.monthly ? 'Month' : f.weekly ? 'Week starting' : 'Date (UTC)', ...f.ser.map(s => s.label), ...(f.total ? ['Total'] : [])], rows: f.x.map((d, i) => [f.monthly ? d.slice(0, 7) : d, ...f.ser.map(s => s.y[i]), ...(f.total ? [f.total.y[i]] : [])]) }; }
  function dataTable(id) {
    const f = frame(id), t = rowsOf(f);
    charts.get(id).table.querySelector('div').innerHTML = table('', t.head, t.rows.reverse().slice(0, 31).map(x => x.map((v, i) => i ? esc(fmt(v, f.unit)) : v))) + (t.rows.length > 31 ? '<p class="note">Latest 31 rows. The CSV holds the whole selected range.</p>' : '');
  }
  function csv(id) {
    const f = frame(id), t = rowsOf(f), a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([[t.head.map(h => h.replace(/,/g, '')), ...t.rows].map(r => r.map(v => v == null ? '' : v).join(',')).join('\n')], { type: 'text/csv' }));
    a.download = `benqi-${id}${CHARTS[id].select ? '-' + charts.get(id).pick : ''}-${f.unit}.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  const UNIT = { usd: 'USD', avax: 'AVAX', savax: 'sAVAX', qi: 'QI', pct: 'percent', rate: 'AVAX per sAVAX', idx: 'index', days: 'days', count: 'count', token: 'tokens' };
  function card(id) {
    const c = CHARTS[id], el = document.createElement('article');
    el.className = 'card' + (c.wide ? ' wide' : '') + (c.hero ? ' hero' : ''); el.id = 'c-' + id;
    const seg = c.views.length > 1 ? `<div class="seg seg-sm" role="radiogroup" aria-label="${esc(c.title)}: view">${c.views.map((v, i) => `<button type="button" role="radio" data-m="${i}" aria-checked="${!i}">${esc(v.id)}</button>`).join('')}</div>` : '';
    const sel = c.select ? `<label class="pick">${esc(c.select)} <select></select></label>` : '';
    el.innerHTML = `<div class="card-head"><div><${c.hero ? 'h2' : 'h3'}>${esc(c.title)}</${c.hero ? 'h2' : 'h3'}><div class="unit">${UNIT[c.unit]}</div></div>${seg}${sel}</div><div class="latest"></div>
      <div class="plot" role="img" aria-label="${esc(c.title)}" style="min-height:${height(c)}px"><div class="skel"></div></div><ul class="legend"></ul>
      <div class="tools"><details class="m"><summary>Method</summary><p>${esc(c.def)}</p><p>Source: ${esc(c.src)}</p>${c.note ? `<p>${esc(c.note)}</p>` : ''}</details>
      <details class="t"><summary>Table</summary><div class="scroll"></div></details><button class="csv" type="button">CSV</button></div>`;
    const r = { card: el, plot: $('.plot', el), latest: $('.latest', el), legend: $('.legend', el), unit: $('.unit', el), table: $('.t', el), view: 0, pick: null };
    $('.csv', el).addEventListener('click', () => csv(id));
    r.table.addEventListener('toggle', () => { if (r.table.open && D[c.file]) dataTable(id); });
    $$('[data-m]', el).forEach(b => b.addEventListener('click', () => { r.view = +b.dataset.m; $$('[data-m]', el).forEach(x => x.setAttribute('aria-checked', String(x === b))); draw(id); }));
    if (c.select) $('select', el).addEventListener('change', e => { r.pick = e.target.value; draw(id); });
    charts.set(id, r);
    return el;
  }
  function fail(id, e) {
    console.error('chart ' + id + ':', e);
    const r = charts.get(id); if (r.u) { try { r.u.destroy(); } catch (_) { /* ignore */ } r.u = null; }
    r.plot.innerHTML = '<p class="err chart-error">This chart could not be drawn. The other charts are not affected.</p>';
  }
  function draw(id) { try { render(id); } catch (e) { fail(id, e); } }
  const queue = []; let pumping = false;
  function pump() { if (!queue.length) { pumping = false; return; } pumping = true; draw(queue.shift()); if (window.requestIdleCallback) requestIdleCallback(pump, { timeout: 120 }); else setTimeout(pump, 16); }
  function enqueue(id) { if (!queue.includes(id)) queue.push(id); if (!pumping) pump(); }
  const seen = id => { charts.get(id).seen = true; enqueue(id); };
  const io = 'IntersectionObserver' in window ? new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { io.unobserve(e.target); seen(e.target.id.slice(2)); } }), { rootMargin: '250px 0px' }) : null;
  const visible = r => !r.card.closest('.tab').hidden;
  const renderAll = () => { for (const [id, r] of charts) if (r.seen) { if (visible(r)) enqueue(id); else r.stale = true; } };

  // ------------------------------------------------------------------ tables and blocks
  function table(caption, head, rows, note) {
    return `<table>${caption ? `<caption>${caption}</caption>` : ''}<thead><tr>${head.map(h => `<th scope="col">${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>${note ? `<p class="note">${note}</p>` : ''}`;
  }
  const box = (id, html) => {                                       // only the table scrolls sideways; its note stays outside
    const el = $('#' + id); el.innerHTML = `<div class="card"><div class="scroll">${html}</div></div>`;
    $$('.scroll > .note', el).forEach(n => el.firstChild.append(n));
  };
  const bar = (v, max, c = '--s1') => `<span class="meter" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, v / max * 100))}%;background:var(${c})"></i></span>`;
  function sortable(id, caption, cols, rows, first, note) {       // cols: [heading, value for sorting, cell html]
    let by = first, down = true;
    const paint = () => {
      const s = [...rows].sort((a, b) => { const x = cols[by][1](a), y = cols[by][1](b); return (typeof x === 'string' ? x.localeCompare(y) * -1 : (x == null ? -1 : x) - (y == null ? -1 : y)) * (down ? -1 : 1); });
      box(id, `<table><caption>${caption}</caption><thead><tr>${cols.map((c, i) => `<th scope="col" aria-sort="${i === by ? (down ? 'descending' : 'ascending') : 'none'}"><button type="button" data-i="${i}">${esc(c[0])}</button></th>`).join('')}</tr></thead><tbody>${s.map(r => `<tr>${cols.map(c => `<td>${c[2](r)}</td>`).join('')}</tr>`).join('')}</tbody></table><p class="note">${note}</p>`);
      $$('#' + id + ' th button').forEach(b => b.addEventListener('click', () => { const i = +b.dataset.i; if (i === by) down = !down; else { by = i; down = true; } paint(); $(`#${id} th button[data-i="${i}"]`).focus(); }));
    };
    paint();
  }

  function overview() {
    const o = D.overview, m = D.meta;
    $('#through').textContent = nice(m.last_complete_day); $('#through').dateTime = m.last_complete_day;
    $('#updated').textContent = m.generated_at.replace('T', ' ').slice(0, 16);
    $('#verdict').textContent = o.verdict; $('#sentence').textContent = o.sentence;
    const K = o.kpis, tiles = [['AVAX staked', 'staked', 'avax'], ['AVAX per sAVAX', 'rate', 'rate'], ['Staking yield, 30-day window', 'yield', 'pct'], ['Share of delegated AVAX', 'share', 'pct'],
      ['Lending deposits', 'deposits', 'usd'], ['Active loans', 'loans', 'usd'], ['Fees, last 30 days', 'fees', 'usd'], ['Revenue, last 30 days', 'revenue', 'usd']];
    const ch = (v, pts, n) => v == null ? `<span>${n}D n/a</span>` : `<span>${n}D <b>${signed(v, x => x.toFixed(Math.abs(x) < 0.1 ? 2 : 1) + (pts ? ' pp' : '%'))}</b></span>`;
    $('#kpis').innerHTML = tiles.map(([t, k, u]) => `<div class="kpi"><h2>${t}</h2><div class="v">${fmt(K[k].value, u)}</div><div class="sub">${K[k].d7 == null ? `<span>Daily record since ${nice(o.history_from)}</span>` : ch(K[k].d7, K[k].points, 7) + ch(K[k].d30, K[k].points, 30)}</div></div>`).join('');
    $('#findings').innerHTML = o.findings.map(f => `<li><b>${esc(f.title)}</b><p>${esc(f.text)}</p></li>`).join('');
    const t = o.tvl;
    box('t-tvl', table(`Total value locked, end of ${nice(m.last_complete_day)}`, ['', 'USD'], [
      ['AVAX behind sAVAX', fmt(t.staking, 'usd')], ['Cash in lending markets', fmt(t.lending, 'usd')], ['<b>Both added up, sAVAX counted twice</b>', `<b>${fmt(t.with, 'usd')}</b>`],
      ['sAVAX deposited in BENQI Lending', '-' + fmt(t.overlap, 'usd')], ['<b>Without double counting</b>', `<b>${fmt(t.without, 'usd')}</b>`], ...(t.llama ? [[`DefiLlama, end of ${nice(t.llama.day)}`, fmt(t.llama.tvl, 'usd')]] : [])],
      'Same method as DefiLlama: loans are not part of TVL and the overlap is removed. DefiLlama also counts the isolated markets.'));
    split(365);
  }
  function split(n) {
    const c = D.overview.changes.find(x => x.days === n), usd = [['AVAX price', c.price, '--s9'], ['Net flows', c.flows, '--s1'], ['Rewards', c.rewards, '--s4']], ax = [null, c.flows_avax, c.rewards_avax];
    const max = Math.max(...usd.map(r => Math.abs(r[1]))), d = c.usd1 - c.usd0;
    const row = ([t, v, col], i) => `<tr><td>${t}</td><td class="dv"><span class="div"><i class="${v < 0 ? 'neg' : ''}" style="width:${Math.abs(v) / max * 50}%;background:var(${col})"></i></span></td><td>${signed(v, x => fmt(x, 'usd'))}</td><td>${ax[i] == null ? '<span class="note">none</span>' : signed(ax[i], x => fmt(x, 'avax'))}</td></tr>`;
    $('#split').innerHTML = `<div class="card"><div class="card-head"><h3>What changed the value of the stake</h3><div class="seg seg-sm" role="radiogroup" aria-label="Period">${D.overview.changes.map(x => `<button type="button" role="radio" data-n="${x.days}" aria-checked="${x.days === n}">${x.days === 365 ? '1Y' : x.days + 'D'}</button>`).join('')}</div></div>
      <p class="split-h">${nice(c.from)}: <b>${fmt(c.usd0, 'usd')}</b> (${fmt(c.avax0, 'avax')}). ${nice(D.meta.last_complete_day)}: <b>${fmt(c.usd1, 'usd')}</b> (${fmt(c.avax1, 'avax')}).</p>
      <div class="scroll"><table class="split-t"><thead><tr><th scope="col">Part</th><th scope="col"></th><th scope="col">USD</th><th scope="col">AVAX</th></tr></thead><tbody>${usd.map(row).join('')}<tr><td><b>Total change</b></td><td></td><td><b>${signed(d, x => fmt(x, 'usd'))}</b></td><td><b>${signed(c.avax1 - c.avax0, x => fmt(x, 'avax'))}</b></td></tr></tbody></table></div>
      <p class="note">Calculated day by day, so the parts add up exactly. AVAX price from ${fmt(c.px0, 'usd')} to ${fmt(c.px1, 'usd')}. Net flows are new stakes minus unstake requests. An unstake is not a sale of AVAX.</p></div>`;
    $$('#split [data-n]').forEach(b => b.addEventListener('click', () => { split(+b.dataset.n); $(`#split [data-n="${b.dataset.n}"]`).focus(); }));
  }

  const BLOCKS = {
    staking() {
      const s = D.staking, q = D.queue, v = D.validators, w = D.where, g = D.peg;
      box('t-events', table('Largest single events, last 365 days', ['Type', 'AVAX', 'Time (UTC)', 'Address', 'Transaction'], s.top.map(e => [esc(e.kind), num(e.avax), when(e.ts), link(e.address), link(e.tx, 'tx')]),
        'Eight largest of each type. An address is not a person, and routers or vaults can act for many people.'));
      const A = q.after, B = q.before, f = (o, k) => o ? fmt(o[k], 'days') : 'n/a', per = (a, b) => b ? p1(a / b * 100) : 'n/a';
      box('t-queue', table('Waiting time before and after the new queue', ['', `Before: ${nice(B.from)} to ${nice(B.to)}`, `Since: ${nice(A.from)} to ${nice(A.to)}`], [
        ['Until AVAX could be claimed, median', fmt(B.ready, 'days') + ' (fixed)', `<b>${f(A.ready, 'median')}</b>`], ['Nine in ten within', fmt(B.ready, 'days') + ' (fixed)', f(A.ready, 'p90')], ['Longest', fmt(B.ready, 'days') + ' (fixed)', f(A.ready, 'max')],
        ['Until AVAX was actually claimed, median', f(B.claim, 'median'), f(A.claim, 'median')], ['Requests', int.format(B.requests), int.format(A.requests)], ['Claimed so far', `${int.format(B.claimed)} (${per(B.claimed, B.requests)})`, `${int.format(A.claimed)} (${per(A.claimed, A.requests)})`]],
        `November 24, 2026 is left out because both systems ran that day. Before: requests counted here were made between 77 and 17 days before the change, so all had time to be claimed or to lapse. Since: waits use ${A.ready ? int.format(A.ready.n) : 0} requests, all older than the oldest one still unpaid.`));
      box('t-queue-now', table(`Queue at the end of ${nice(D.meta.last_complete_day)}`, ['', ''], [['AVAX waiting or ready', num(q.waiting)], ['AVAX already set aside', num(q.funded)], ['Open requests', int.format(q.open)], ['of which ready to claim', int.format(q.open_ready)]], 'New requests join the end of the queue. AVAX from new stakes, rewards and ended delegations pays it in order.'));
      box('t-share', table(`BENQI in Avalanche staking, ${when(v.as_of)} UTC`, ['Measure', 'BENQI', 'Network', 'Share'], [
        ['AVAX delegated', num(v.delegated), num(v.network_delegated), `<b>${p2(v.share_delegated)}</b>`], ['All staked AVAX', num(v.delegated), num(v.total_stake), p2(v.share_total)], ['Number of delegations', int.format(v.delegations), int.format(v.network_delegations), p2(v.share_count)], ['Validators', int.format(v.validators), int.format(v.network_validators), p2(v.validators / v.network_validators * 100)]],
        'Three different denominators that should not be mixed. Delegating to a validator is not running it, and it gives no control over how the validator votes.'));
      box('t-split', table('Where the AVAX behind sAVAX is', ['', 'AVAX', 'Share'], [...v.split.map(([k, x]) => [esc(k), num(x), p2(x / v.backing * 100)]), ['<b>Backing of all sAVAX</b>', num(v.backing), '']],
        `Both chains read together at ${when(v.as_of)} UTC, so the total can differ from the end of the day. AVAX waits in the wallet between two delegations and earns nothing there. ${v.funded_validators} validators send their own rewards to BENQI's address; the largest of them stakes ${num(v.funded_max)} AVAX.`));
      const max = Math.max(...v.nodes.map(n => n.stake));
      sortable('t-nodes', 'Validators BENQI delegates to', [['Validator', n => n.node, n => link(n.node, 'validators', n.node.slice(0, 13) + '...' + n.node.slice(-4))], ['AVAX from BENQI', n => n.stake, n => num(n.stake) + ' ' + bar(n.stake, max)], ['Share', n => n.stake, n => p2(n.stake / v.delegated * 100)], ['Delegations', n => n.count, n => int.format(n.count)], ['Own stake', n => n.self, n => num(n.self)], ['Fee', n => n.fee, n => p1(n.fee)], ['Uptime', n => n.uptime, n => p2(n.uptime)]],
        v.nodes, 1, `The largest validator holds ${p1(v.top[1])} of BENQI's delegated AVAX, the top 5 ${p1(v.top[5])}, the top 10 ${p1(v.top[10])}. Uptime is what one public node sees ${ONE}.`);
      const P = v.pools;
      box('t-pools', table('Open Pool and Miles Pool', ['', 'Miles Pool', 'Open Pool'], [['Target since October 11, 2026', '35%', '65%'], ['Active stake now', 'at least ' + p1(P.over2_now), 'at most ' + p1(100 - P.over2_now)], ...(P.over2_started != null ? [[`Stake started since ${nice(P.from)}`, 'at least ' + p1(P.over2_started), 'at most ' + p1(100 - P.over2_started)]] : [])],
        'The chain does not record which pool a delegation came from, so an exact split cannot be proven. The Open Pool only accepts validators with a fee of 2%, so stake at a higher fee must come from the Miles Pool. That gives a lower limit for Miles, not a measurement.'));
      box('t-groups', table(`Who holds sAVAX, end of ${nice(D.meta.last_complete_day)}`, ['Group', 'sAVAX', 'Share', ''], w.groups.map(([k, x, p]) => [esc(k), num(x), p1(p), bar(p, 100)]), 'The 100 largest holders are sorted by what their address is on chain: a wallet, a pool that lists sAVAX, or another contract. Protocols are named only where their contract was verified.'));
      box('t-holders', table('Largest sAVAX holders', ['Address', 'Type', 'sAVAX'], w.rows.slice(0, 12).map(r => [link(r.address), r.name ? esc(r.name) : { wallet: 'Wallet', contract: 'Contract', pool: 'DEX pool' }[r.kind], num(r.amount)]), 'Owners of unnamed addresses are not known.'));
      box('t-peg', table('sAVAX / AVAX pools', ['Pool', 'sAVAX', 'AVAX', 'Price', 'Gap', ''], g.pools.map(x => [`<a href="${SCAN}address/${x.address}" target="_blank" rel="noopener">${esc(x.name)}</a>`, num(x.savax), num(x.avax), x.price.toFixed(4), signed(x.gap, y => y.toFixed(2) + '%'), x.used ? '<span class="tag">used</span>' : '']), 'The chart uses the pool holding the most value. Small or idle pools can show stale prices.'));
    },
    lending() {
      const l = D.lending, r = D.risk, c = D.concentration, q = D.liquidations, y = D.legacy, day = nice(D.meta.last_complete_day);
      const st = t => t.mint_paused && t.borrow_paused ? '<span class="tag">deposits and loans paused</span>' : t.borrow_paused ? '<span class="tag">loans paused</span>' : t.mint_paused ? '<span class="tag">deposits paused</span>' : 'Open';
      sortable('t-markets', `Core markets, end of ${day}`, [['Asset', t => t.asset, t => link(t.address, 'address', t.asset)], ['Deposits', t => t.deposits_usd, t => fmt(t.deposits_usd, 'usd')], ['Loans', t => t.borrows_usd, t => fmt(t.borrows_usd, 'usd')], ['Lent out', t => t.util, t => p1(t.util)], ['Cash available', t => t.cash_usd, t => fmt(t.cash_usd, 'usd')],
        ['Supply APY', t => t.supply_apy, t => p2(t.supply_apy)], ['Borrow APY', t => t.borrow_apy, t => p2(t.borrow_apy)], ['Collateral factor', t => t.cf, t => t.cf.toFixed(0) + '%'], ['Status', t => (t.mint_paused ? 1 : 0) + (t.borrow_paused ? 2 : 0), st]], l.table, 1, 'Click a heading to sort. APY is the rate at the end of the day, compounded daily, without any reward programs. It changes with use.');
      const mx = Math.max(...r.bands.map(b => b.debt));
      box('t-bands', table(`Loans by health factor, end of ${nice(r.as_of)}`, ['Health factor', 'Loans', 'Share', 'Borrowers', ''], r.bands.map(b => [b.label, fmt(b.debt, 'usd'), p1(b.debt / r.debt * 100), int.format(b.accounts), bar(b.debt, mx, '--s2')]), `Collateral times its collateral factor, divided by debt. Below 1 a loan can be liquidated. ${int.format(r.borrowers)} addresses owe at least $1; another ${int.format(r.small)} owe less, ${fmt(r.small_debt, 'usd')} in total. Together they add up to every market's total. A low number describes a position today and is not a forecast.`));
      box('t-stress', table('If AVAX and sAVAX fell together', ['Fall', 'Loans below health factor 1', 'Collateral behind them', 'Borrowers'], r.stress.map(s => [s.shock ? '-' + s.shock + '%' : 'Today', fmt(s.debt, 'usd'), fmt(s.collateral, 'usd'), int.format(s.accounts)]), `A what-if at one moment: every other price stays the same and nobody repays or adds collateral. AVAX and sAVAX are ${p1(r.avax_collateral)} of all collateral.`));
      box('t-bad', table('Loans worth more than their collateral', ['', ''], [['Uncovered debt', fmt(r.bad_debt, 'usd')], ['Addresses', int.format(r.bad_accounts)], ['Share of all loans', p2(r.bad_debt / r.debt * 100)]], 'Debt minus collateral for every address that owes at least $1 and has less collateral than debt at BENQI\'s oracle prices.'));
      const Sx = q.sums, L = (k, t) => [t, fmt(Sx[k][0], 'usd'), int.format(Sx[k][1]), int.format(Sx[k][2])];
      box('t-liqsum', table('Liquidations in total', ['Period', 'Debt repaid', 'Liquidations', 'Borrowers'], [L('30', '30 days'), L('365', '1 year'), L('all', `Since ${nice(q.first)}`)], 'Core markets only. One loan can be liquidated in several steps.'));
      box('t-pairs', table('What was liquidated, last 365 days', ['Collateral taken', 'Debt repaid', 'USD', 'Count'], q.pairs['365'].map(x => [esc(x.collateral), esc(x.debt), fmt(x.usd, 'usd'), int.format(x.count)]), 'Eight largest pairs.'));
      box('t-liqtop', table('Largest liquidations, last 365 days', ['Time (UTC)', 'Debt repaid', 'Asset', 'Collateral taken', 'Asset', 'Transaction'], q.top.map(x => [when(x.ts), fmt(x.usd, 'usd'), esc(x.debt), fmt(x.seized_usd, 'usd'), esc(x.collateral), link(x.tx, 'tx')]), 'The liquidator receives about 10% more collateral than the debt repaid.'));
      const t3 = a => a ? a.map(p1).join(' / ') : 'none';
      box('t-conc', table(`Share held by the largest 1 / 5 / 10 addresses, end of ${nice(c.as_of)}`, ['Market', 'Deposits', 'Top 1 / 5 / 10 suppliers', 'Loans', 'Top 1 / 5 / 10 borrowers', 'Borrowers'], c.rows.map(x => [esc(x.asset), fmt(x.deposits_usd, 'usd'), t3(x.supply), fmt(x.borrows_usd, 'usd'), t3(x.borrow), x.borrow ? int.format(x.borrowers) : ''], ), `Across all markets the largest borrower owes ${p1(c.loans[0])} of all loans, the top 5 ${p1(c.loans[1])} and the top 10 ${p1(c.loans[2])}. An address can be a contract holding funds for many people.`));
      box('t-borrowers', table('Largest borrowers', ['Address', 'Debt', 'Share', 'Collateral', 'Health factor', 'Owes', 'Against'], c.borrowers.map(x => [link(x.address), fmt(x.debt, 'usd'), p1(x.share), fmt(x.collateral, 'usd'), x.hf.toFixed(3), esc(x.assets.join(', ')), esc(x.against.join(', '))]), 'Owners are not known and no claim is made about them.'));
      const lg = (n, a, k) => a.map(x => [esc(x.asset), k, fmt(x.deposits_usd, 'usd'), fmt(x.borrows_usd, 'usd'), fmt(x.cash_usd, 'usd'), x.cf.toFixed(0) + '%', st(x)]);
      box('t-legacy', table(`Legacy and isolated markets, end of ${nice(y.as_of)}`, ['Asset', 'Group', 'Deposits', 'Loans', 'Cash', 'Collateral factor', 'Status'], [...lg('', y.core, 'Core'), ...lg('', y.isolated, 'Isolated')],
        `Isolated Ecosystem Markets were paused on May 4, 2026 after an attack on a price oracle, and are being wound down. They are outside every other figure on this page except where stated ${ONE}.`));
    },
    qi() {
      const q = D.qi, i = q.ignite;
      box('t-power', table(`Concentration, end of ${nice(D.meta.last_complete_day)}`, ['', 'Top 1', 'Top 5', 'Top 10'], [['QI staked', ...q.qi_top.map(p1)], ['Miles', ...q.miles_top.map(p1)]], `${int.format(q.stakers)} addresses stake ${num(q.staked_now)} QI. Miles grow over time with staked QI and decide how much weight an address has when Miles Pool validators are chosen. Counted for every staker, including Miles that have built up but were not claimed.`));
      box('t-stakers', table('Addresses with the most Miles', ['Address', 'QI staked', 'Miles', 'Share of Miles'], q.top.map(x => [link(x.address), num(x.qi), num(x.miles), p1(x.miles / q.miles * 100)]), 'Owners are not known. An address can be a contract that votes for many people.'));
      const mo = Object.entries(i.months);
      box('t-ignite', table(`Ignite, end of ${nice(D.meta.last_complete_day)}`, ['', ''], [['Registrations the contract holds now', int.format(i.open)], ['AVAX lent to them', num(i.subsidised)], [`Registrations since ${i.from ? nice(i.from) : 'launch'}`, int.format(i.total)], ['of which paid a fee', int.format(i.paid)], ...i.fees.map(([t, v]) => [`Fees or deposits paid in ${esc(t)}`, num(v)])],
        `Ignite lets people start a validator with part of the stake supplied by BENQI. From NewRegistration events in their current format; registrations in older formats are not included ${ONE}.`));
      box('t-ignite-m', table('New Ignite registrations by month', ['Month', 'Registrations', ''], mo.map(([m, n]) => [m, int.format(n), bar(n, Math.max(...mo.map(x => x[1])))]), 'Months without a registration are not listed.'));
    },
  };

  // ------------------------------------------------------------------ health and checks
  function health(h) {
    const el = $('#health'), st = $('#stale');
    if (!h) { el.textContent = 'Status unknown'; return; }
    const age = (Date.now() / 1000 - tsOf(D.meta ? D.meta.last_complete_day : h.last_good_day || '1970-01-01')) / DAY;      // finished yesterday: between 1 and 2 days
    if (h.status !== 'ok') { el.className = 'pill bad'; el.textContent = 'Stale: last refresh failed'; }
    else if (age > 3) { el.className = 'pill bad'; el.textContent = 'Stale data'; }
    else { el.className = 'pill ok'; el.innerHTML = `${+h.passed} checks passed` + (h.warnings ? `<span class="more">, ${+h.warnings} note${h.warnings > 1 ? 's' : ''}</span>` : ''); }
    if (el.classList.contains('bad')) { st.hidden = false; st.textContent = `The latest refresh did not publish new data. This page shows the last data that passed every check${D.meta ? ', through ' + nice(D.meta.last_complete_day) : ''}.`; }
    el.title = `Checked ${h.checked_at}`;
  }
  function checks(v) {
    const d = c => c.max_diff_pct != null ? c.max_diff_pct.toFixed(3) + '%' : c.diff_pct != null ? c.diff_pct.toFixed(3) + '%' : '';
    box('checks', table(`Checks for ${nice(v.last_complete_day)}: ${v.summary.pass} passed, ${v.summary.warn} notes, ${v.summary.fail} failed`, ['Result', 'Check', 'Largest difference', 'Tolerance', 'Detail'],
      v.checks.map(c => [`<span class="st ${c.status}">${{ pass: 'Pass', warn: 'Note', fail: 'Fail' }[c.status]}</span>`, esc(c.name), d(c), c.tolerance_pct != null ? c.tolerance_pct + '%' : '', esc((c.detail || '').slice(0, 160))]),
      'A failed check blocks publishing. Notes are comparisons that are logged only. Full report: <a href="data/validation.json">validation.json</a>, <a href="data/health.json">health.json</a>.'));
  }

  // ------------------------------------------------------------------ start
  const started = {};
  function start(id) {                                            // load a tab's data the first time it is opened
    if (started[id]) { for (const r of charts.values()) if (r.stale && visible(r)) { r.stale = false; enqueue(r.card.id.slice(2)); } return; }
    started[id] = true;
    const tab = $('#' + id), ids = $$('[data-chart]', tab).map(h => h.dataset.chart);
    $$('[data-chart]', tab).forEach(h => h.replaceWith(card(h.dataset.chart)));
    if (id === 'method') { load('validation').then(checks).catch(e => { $('#checks').textContent = 'Could not load the validation report: ' + e.message; }); return; }
    Promise.all([...tab.dataset.files.split(','), 'overview', 'meta'].map(load)).then(() => {
      ids.forEach(x => {
        const c = CHARTS[x], r = charts.get(x);
        if (c.select) { const o = D[c.file].options, s = $('select', r.card); o.forEach(y => s.add(new Option(y.label, y.id))); r.pick = o[0].id; }
        if (io && !EAGER) io.observe(r.card); else seen(x);
      });
      if (BLOCKS[id]) BLOCKS[id]();
    }).catch(e => { console.error(e); tab.insertAdjacentHTML('beforeend', `<p class="err">Could not load data: ${esc(e.message)}</p>`); });
  }
  function show(id, sub) {
    S.tab = id;
    TABS.forEach(t => { $('#' + t).hidden = !EAGER && t !== id; const a = $(`.nav a[href="#${t}"]`); if (t === id) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
    $('#controls').hidden = id === 'method';
    const u = S.unit[id]; $('#unit').hidden = !u;
    if (u) $$('#unit button').forEach(b => b.setAttribute('aria-checked', String(b.dataset.v === u)));
    start(id);
    if (sub) sub.scrollIntoView(); else if (!EAGER) window.scrollTo(0, 0);
  }
  function route() {
    const h = location.hash.slice(1), el = h && document.getElementById(h);
    if (TABS.includes(h)) return show(h);
    const tab = el && el.closest('.tab');
    show(tab ? tab.id : 'overview', tab ? el : null);
  }
  function radios(g, on) {
    g.addEventListener('click', e => { const b = e.target.closest('button'); if (b) { $$('button', g).forEach(x => x.setAttribute('aria-checked', String(x === b))); on(b.dataset.v); } });
    g.addEventListener('keydown', e => { if (!/^Arrow(Left|Right)$/.test(e.key)) return; const b = $$('button', g), i = b.indexOf(document.activeElement), n = b[(i + (e.key === 'ArrowRight' ? 1 : b.length - 1)) % b.length]; n.focus(); n.click(); });
  }
  function init() {
    if (Q.has('range')) S.range = Number(Q.get('range')) || 0;
    if (Q.has('unit')) S.unit = { staking: Q.get('unit'), lending: Q.get('unit') };
    $$('#range button').forEach(b => b.setAttribute('aria-checked', String(+b.dataset.v === S.range)));
    radios($('#range'), v => { S.range = +v; renderAll(); });
    radios($('#unit'), v => { S.unit[S.tab] = v; for (const [id, r] of charts) if (r.seen && CHARTS[id].fx && visible(r)) enqueue(id); });
    const t = $('#theme'), cur = () => document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    const name = () => t.setAttribute('aria-label', `Switch to ${cur() === 'dark' ? 'light' : 'dark'} theme`);
    t.addEventListener('click', () => { const v = cur() === 'dark' ? 'light' : 'dark'; document.documentElement.dataset.theme = v; try { localStorage.setItem('theme', v); } catch (e) { /* private mode */ } name(); renderAll(); });
    name();
    Promise.all([load('overview'), load('meta')]).then(overview).catch(e => { $('#sentence').textContent = 'Could not load data: ' + e.message; })
      .then(() => fetch('data/health.json', { cache: 'no-cache' })).then(r => r.ok ? r.json() : null).then(health).catch(() => health(null));
    window.addEventListener('hashchange', route);
    route();
    if (EAGER) TABS.forEach(start);
    let rt, wide = window.innerWidth;
    window.addEventListener('resize', () => { if (window.innerWidth === wide) return; wide = window.innerWidth; clearTimeout(rt); rt = setTimeout(renderAll, 150); });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
