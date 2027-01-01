/* Live positions from Hyperliquid's public API, and the parts of the page that use them.
   No framework, no build step, no tracking. Everything works from the snapshot
   if the network does not answer, and says so. */
(function () {
  'use strict';
  const API = 'https://api.hyperliquid.xyz/info';
  const WS = 'wss://api.hyperliquid.xyz/ws';
  const MIN_USD = 1e6;
  const snap = window.HD_SNAPSHOT;
  const state = { prices: { ...snap.prices }, positions: snap.positions, wallets: snap.wallets, live: false, at: snap.at * 1000 };
  const listeners = new Set();

  /* ── Words and numbers ─────────────────────────────────────── */
  const usd = (v) => {
    const a = Math.abs(v), sign = v < 0 ? '−' : '';
    if (a >= 1e9) return `${sign}$${(a / 1e9).toFixed(2)}B`;
    if (a >= 1e6) return `${sign}$${(a / 1e6).toFixed(1)}M`;
    if (a >= 1e3) return `${sign}$${(a / 1e3).toFixed(0)}K`;
    return `${sign}$${a.toFixed(0)}`;
  };
  const price = (v) => '$' + v.toLocaleString('en-US', v >= 1000 ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: v < 1 ? 4 : 2 });
  const wallet = (a) => `${a.slice(0, 6)}…${a.slice(-4)}`;
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;     // never innerHTML: these strings come from an API
    return n;
  };

  /** A position with everything derived from the current price. */
  function view(p) {
    const px = state.prices[p.c] || p.e;
    return { ...p, px, long: p.s > 0, usd: Math.abs(p.s) * px, pnl: p.s * (px - p.e), dist: p.l ? Math.abs(px - p.l) / px : Infinity };
  }
  const positions = (coin) => state.positions.map(view).filter((p) => p.usd >= MIN_USD && (!coin || p.c === coin)).sort((a, b) => b.usd - a.usd);

  /* ── Data ──────────────────────────────────────────────────── */
  const post = async (body) => {
    const r = await fetch(API, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(9000) });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  };
  const emit = () => listeners.forEach((f) => f(state));

  async function refreshPositions() {
    const queue = [...state.wallets], found = [];
    let failed = 0;
    await Promise.all(Array.from({ length: 6 }, async () => {
      while (queue.length) {
        const a = queue.shift();
        try {
          const d = await post({ type: 'clearinghouseState', user: a });
          for (const { position: p } of d.assetPositions) {
            found.push({ a, c: p.coin, s: +p.szi, e: +p.entryPx, l: p.liquidationPx ? +p.liquidationPx : null, x: p.leverage.value });
          }
        } catch { failed++; }
      }
    }));
    if (failed > state.wallets.length / 4) throw new Error('incomplete');
    state.positions = found;
    state.live = true;
    state.at = Date.now();
    emit();
  }

  function followPrices() {
    let ws, last = 0, wait = 1000;
    const open = () => {
      ws = new WebSocket(WS);
      ws.onopen = () => { wait = 1000; ws.send(JSON.stringify({ method: 'subscribe', subscription: { type: 'allMids' } })); };
      ws.onmessage = (m) => {
        const d = JSON.parse(m.data);
        if (d.channel !== 'allMids') return;
        for (const c in state.prices) if (d.data.mids[c]) state.prices[c] = +d.data.mids[c];
        for (const p of state.positions) if (d.data.mids[p.c]) state.prices[p.c] = +d.data.mids[p.c];
        if (Date.now() - last > 900) { last = Date.now(); emit(); }
      };
      ws.onclose = () => { if (!document.hidden) setTimeout(open, wait = Math.min(wait * 2, 30000)); };
    };
    open();
    document.addEventListener('visibilitychange', () => { if (document.hidden) ws.close(); else if (ws.readyState > 1) open(); });
  }

  let following = false;
  async function connect() {
    try {
      const mids = await post({ type: 'allMids' });
      for (const c in mids) if (!c.startsWith('@')) state.prices[c] = +mids[c];
      await refreshPositions();
      if (!following) { following = true; followPrices(); }
    } catch { state.failed = true; emit(); }
  }
  async function start() {
    emit();
    await connect();
    setInterval(() => { if (!document.hidden) connect(); }, 60000);
  }

  function status(node) {
    const draw = () => {
      node.classList.toggle('is-live', state.live);
      const s = Math.round((Date.now() - state.at) / 1000);
      node.textContent = state.live
        ? `Live from Hyperliquid, positions checked ${s < 5 ? 'just now' : s + 's ago'}`
        : `${state.failed ? 'Could not reach Hyperliquid. Showing data saved' : 'Loading live data. Showing data saved'} on ${new Date(snap.at * 1000).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })}`;
    };
    draw(); setInterval(draw, 1000); listeners.add(draw);
  }

  /* ── Table of the largest positions ────────────────────────── */
  function table(root, { rows = 8, coins = ['', 'BTC', 'ETH', 'HYPE', 'SOL'] } = {}) {
    let coin = '', open = null, shape = '';
    const bar = el('div', 'tbl-coins'); bar.setAttribute('role', 'group'); bar.setAttribute('aria-label', 'Coin');
    coins.forEach((c) => {
      const b = el('button', '', c || 'All coins'); b.type = 'button';
      b.onclick = () => { coin = c; open = null; draw(true); };
      b.dataset.c = c; bar.append(b);
    });
    const st = el('p', 'status');
    const head = el('div', 'tbl-head'); head.append(bar, st);
    const t = el('table', 'tbl');
    const hr = t.createTHead().insertRow();
    [['Trader', ''], ['Position', ''], ['Size', 'n'], ['Entry price', 'n wide'], ['Liquidated at', 'n mid'], ['Room left', 'room'], ['Profit or loss', 'n']].forEach(([x, c]) => { const th = el('th', c, x); th.scope = 'col'; hr.append(th); });
    const body = t.createTBody();
    const scroll = el('div', 'tbl-wrap'); scroll.append(t);
    root.append(head, scroll); status(st);

    const cells = (tr, p, sub) => {
      const who = el('td', 'who');
      if (sub) who.append(el('span', 'sub', 'same trader'));
      else {
        const b = el('button', 'who-btn', wallet(p.a)); b.type = 'button'; b.setAttribute('aria-expanded', String(open === p.a + p.c));
        b.onclick = () => { open = open === p.a + p.c ? null : p.a + p.c; draw(true); };
        who.append(b);
      }
      const pos = el('td'); pos.append(el('b', 'coin', p.c), ' ', el('span', p.long ? 'long' : 'short', p.long ? 'long' : 'short'), ' ', el('span', 'lev', p.x + 'x'));
      tr.append(who, pos);
      ['usd', 'entry', 'liq', 'room', 'pnl'].forEach((k) => tr.append(el('td', { usd: 'n size', entry: 'n wide', liq: 'n mid', room: 'room', pnl: 'n pnl' }[k])));
      const room = tr.querySelector('td.room'), m = el('span', 'meter'); m.append(el('i')); room.append(m, el('span', 'pct'));
    };
    const fill = (tr, p) => {
      tr.querySelector('.size').textContent = usd(p.usd);
      tr.querySelector('.wide').textContent = price(p.e);
      tr.querySelector('.mid').textContent = p.l ? price(p.l) : 'none';
      const near = p.dist < 0.1;
      tr.querySelector('.meter i').style.width = `${Math.min(100, p.dist * 100)}%`;
      tr.querySelector('.room').classList.toggle('near', near);
      tr.querySelector('.pct').textContent = p.dist === Infinity ? '' : p.dist > 9.99 ? '>999%' : `${(p.dist * 100).toFixed(1)}%`;
      const pnl = tr.querySelector('.pnl'); pnl.textContent = (p.pnl >= 0 ? '+' : '') + usd(p.pnl); pnl.className = 'n pnl ' + (p.pnl >= 0 ? 'up' : 'down');
    };
    function draw(force) {
      bar.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.c === coin)));
      const list = [];
      for (const p of positions(coin).slice(0, rows)) {
        list.push([p, false]);
        if (open !== p.a + p.c) continue;
        const others = state.positions.map(view).filter((q) => q.a === p.a && q.c !== p.c).sort((a, b) => b.usd - a.usd).slice(0, 5);
        if (others.length) others.forEach((q) => list.push([q, true])); else list.push([null, true]);
      }
      const next = list.map(([p, s]) => (p ? p.a + p.c : 'empty') + s).join();
      if (force || next !== shape) {
        const had = document.activeElement && body.contains(document.activeElement) ? document.activeElement.textContent : null;
        shape = next; body.replaceChildren();
        list.forEach(([p, s]) => { const tr = body.insertRow(); if (s) tr.className = 'child'; if (p) cells(tr, p, s); else { const td = tr.insertCell(); td.colSpan = 7; td.append(el('span', 'sub', 'This trader has no other large positions.')); } });
        if (had) [...body.querySelectorAll('.who-btn')].find((b) => b.textContent === had)?.focus();
      }
      list.forEach(([p], i) => { if (p) fill(body.rows[i], p); });
    }
    listeners.add(() => draw()); draw(true);
  }

  /* ── Drag the price ────────────────────────────────────────── */
  function dragPrice(root, { coins = ['BTC', 'ETH', 'HYPE'], start = -0.12 } = {}) {
    let coin = coins[0], move = start, touched = false;
    const NS = 'http://www.w3.org/2000/svg', LOW = -0.5, HIGH = 0.5;
    const top = el('div', 'drag-top'), say = el('p', 'drag-say'); say.setAttribute('aria-live', 'polite');
    const pick = el('div', 'tbl-coins'); pick.setAttribute('role', 'group'); pick.setAttribute('aria-label', 'Coin');
    coins.forEach((c) => { const b = el('button', '', c); b.type = 'button'; b.onclick = () => { coin = c; build(); }; b.dataset.c = c; pick.append(b); });
    top.append(say, pick);
    const svg = document.createElementNS(NS, 'svg'); svg.setAttribute('class', 'drag-svg'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Liquidation prices of the largest positions along the price axis');
    const range = el('input', 'drag-range'); range.type = 'range'; range.min = LOW * 1000; range.max = HIGH * 1000; range.step = 5; range.setAttribute('aria-label', 'Imagined price change');
    const box = el('div', 'drag-box'); box.append(svg, range);
    const note = el('div', 'drag-foot'), st = el('p', 'status'), back = el('button', 'linkish', 'Back to the current price'); back.type = 'button';
    back.onclick = () => { move = 0; paint(); }; note.append(st, back);
    root.append(top, box, note); status(st);
    const make = (tag, attrs, parent = svg) => { const n = document.createElementNS(NS, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); parent.append(n); return n; };

    let W = 1000, H = 380, bars = [], placed = [], handle, line, nowLine, nowText, hText, shade;
    const PAD = 14, BASE = () => H - 34;
    const x = (m) => PAD + (m - LOW) / (HIGH - LOW) * (W - PAD * 2);
    function build() {
      W = Math.max(320, Math.round(box.clientWidth)); H = W < 640 ? 300 : 400;
      svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.replaceChildren(); svg.style.height = H + 'px';
      pick.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.c === coin)));
      shade = make('rect', { class: 'shade', y: 0, height: BASE() });
      make('line', { class: 'axis', x1: PAD, x2: W - PAD, y1: BASE(), y2: BASE() });
      bars = [];
      const px = state.prices[coin];
      const list = positions(coin).filter((p) => p.l && p.l / px - 1 > LOW && p.l / px - 1 < HIGH);
      const max = Math.max(...list.map((p) => p.usd), 1), bw = W < 640 ? 7 : 10;
      // Bars at nearly the same price stack instead of hiding each other.
      const slots = new Map();
      list.sort((a, b) => b.usd - a.usd).forEach((p) => {
        const slot = Math.round(x(p.l / px - 1) / (bw + 2)); (slots.get(slot) || slots.set(slot, []).get(slot)).push(p);
      });
      const tallest = Math.max(...[...slots.values()].map((s) => s.reduce((t, p) => t + p.usd, 0)), max);
      slots.forEach((group, slot) => {
        let y = BASE();
        group.forEach((p) => {
          const h = Math.max(3, p.usd / tallest * (BASE() - 74));
          const r = make('rect', { class: p.long ? 'bar long' : 'bar short', x: slot * (bw + 2) - bw / 2, y: y - h + 1, width: bw, height: Math.max(2, h - 2), rx: 2 });
          y -= h; bars.push({ r, p, x: slot * (bw + 2), top: y });
        });
      });
      // Label the biggest bars, but only where the text has clear space around it.
      placed = [];
      bars.slice().sort((a, b) => b.p.usd - a.p.usd).slice(0, W < 640 ? 2 : 4).forEach((b) => {
        const y = b.top - 8, clash = bars.some((o) => o !== b && Math.abs(o.x - b.x) < 30 && o.top < y + 4)
          || placed.some((o) => Math.abs(o.x - b.x) < 62 && Math.abs(o.y - y) < 20) || Math.abs(b.x - x(0)) < 30;
        if (clash) return;
        const t = make('text', { class: 'bar-label', x: b.x, y, 'text-anchor': 'middle' }); t.textContent = usd(b.p.usd);
        placed.push({ x: b.x, y, t });
      });
      nowLine = make('line', { class: 'now', y1: 30, y2: BASE() }); nowText = make('text', { class: 'now-label', y: BASE() + 22, 'text-anchor': 'middle' });
      line = make('line', { class: 'drag-line', y1: 30, y2: BASE() });
      handle = make('g', { class: 'handle' }); make('rect', { x: -56, y: 2, width: 112, height: 30, rx: 15 }, handle); hText = make('text', { y: 22, 'text-anchor': 'middle' }, handle);
      paint();
    }
    function paint() {
      const px = state.prices[coin], target = px * (1 + move), mx = x(move), zero = x(0);
      range.value = move * 1000;
      const hit = bars.filter(({ p }) => (p.long ? p.l >= target && p.l <= px : p.l <= target && p.l >= px));
      bars.forEach((b) => b.r.classList.toggle('hit', hit.includes(b)));
      shade.setAttribute('x', Math.min(mx, zero)); shade.setAttribute('width', Math.abs(mx - zero));
      [nowLine, line].forEach((l, i) => { l.setAttribute('x1', i ? mx : zero); l.setAttribute('x2', i ? mx : zero); });
      nowText.setAttribute('x', zero); nowText.textContent = `now ${price(px)}`;
      placed.forEach((o) => { o.t.style.visibility = Math.abs(o.x - mx) < 30 ? 'hidden' : ''; });
      handle.setAttribute('transform', `translate(${Math.max(58, Math.min(W - 58, mx))},0)`); hText.textContent = price(target);
      const total = hit.reduce((t, b) => t + b.p.usd, 0), pct = Math.abs(move * 100).toFixed(1).replace('.0', '');
      say.replaceChildren();
      if (Math.abs(move) < 0.003) say.append(`${coin} is at ${price(px)}. Drag the price to see who gets liquidated.`);
      else {
        say.append(`If ${coin} ${move < 0 ? 'falls' : 'rises'} ${pct}%, `);
        say.append(el('strong', move < 0 ? 'down' : 'up', hit.length ? `${hit.length} of these positions, worth ${usd(total)}, ${hit.length === 1 ? 'is' : 'are'} liquidated` : 'none of these positions is liquidated'), '.');
      }
      back.hidden = Math.abs(move) < 0.003; range.setAttribute('aria-valuetext', say.textContent);
    }
    const fromEvent = (e) => { const b = svg.getBoundingClientRect(); move = Math.max(LOW, Math.min(HIGH, ((e.clientX - b.left) * W / b.width - PAD) / (W - PAD * 2) * (HIGH - LOW) + LOW)); touched = true; paint(); };
    svg.addEventListener('pointerdown', (e) => { svg.setPointerCapture(e.pointerId); fromEvent(e); });
    svg.addEventListener('pointermove', (e) => { if (svg.hasPointerCapture(e.pointerId)) fromEvent(e); });
    range.addEventListener('input', () => { move = range.value / 1000; touched = true; paint(); });
    let wasLive = false;
    listeners.add(() => { if (state.live !== wasLive || state.at !== listeners.at) { wasLive = state.live; listeners.at = state.at; build(); } else paint(); });
    new ResizeObserver(() => { if (Math.abs(box.clientWidth - W) > 2) build(); }).observe(box);
    build();
  }

  /* ── Real screens ──────────────────────────────────────────── */
  const VIEWS = [
    ['whales', '2', 'Whales', 'The largest open positions, with entry, liquidation price and profit.'],
    ['wallet', 'Enter', 'One wallet', 'Press enter on a trader to open everything they hold.'],
    ['near', '3', 'Near liquidation', 'Who is closest to being wiped out, right now.'],
    ['heatmap', '4', 'Heatmap', 'How many dollars get liquidated at each price.'],
    ['flow', '5', 'Order flow', 'Whether buyers or sellers are more aggressive, per exchange.'],
    ['liqs', '6', 'Liquidations', 'Confirmed liquidations from four exchanges as they happen.'],
    ['market', '7', 'Market', 'Price, volume, open interest and funding for every coin.'],
  ];
  function screens(list, pre, caption) {
    const tabs = VIEWS.map(([id, key, name, what], i) => {
      const b = el('button', 'view-tab'); b.type = 'button'; b.setAttribute('role', 'tab'); b.id = 'tab-' + id; b.setAttribute('aria-controls', pre.id);
      b.append(el('kbd', '', key), el('b', '', name), el('span', '', what)); b.onclick = () => show(i); list.append(b); return b;
    });
    list.setAttribute('role', 'tablist'); list.setAttribute('aria-label', 'Views');
    function show(i) {
      tabs.forEach((t, j) => { t.setAttribute('aria-selected', String(i === j)); t.tabIndex = i === j ? 0 : -1; });
      pre.innerHTML = window.HD_SCREENS[VIEWS[i][0]];      // our own captured markup
      pre.setAttribute('aria-labelledby', tabs[i].id); pre.scrollLeft = 0; if (caption) caption.textContent = VIEWS[i][3];
    }
    list.addEventListener('keydown', (e) => {
      const i = tabs.indexOf(document.activeElement), d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
      if (i < 0 || !d) return; e.preventDefault(); const n = (i + d + tabs.length) % tabs.length; show(n); tabs[n].focus();
    });
    show(0);
  }

  function copyButtons() {
    document.querySelectorAll('[data-copy]').forEach((b) => b.addEventListener('click', async () => {
      const label = b.querySelector('.copy-label') || b, was = label.textContent;
      try { await navigator.clipboard.writeText(b.dataset.copy); label.textContent = 'Copied'; } catch { label.textContent = 'Select and copy'; }
      setTimeout(() => { label.textContent = was; }, 1600);
    }));
  }
  function stars() {
    fetch('https://api.github.com/repos/Co-Messi/HyperData-Terminal').then((r) => r.ok ? r.json() : null).then((d) => {
      if (d) document.querySelectorAll('[data-stars]').forEach((n) => { n.textContent = d.stargazers_count.toLocaleString('en-US'); n.hidden = false; });
    }).catch(() => {});
  }

  window.HD = { state, positions, post, on: (f) => listeners.add(f), start, table, dragPrice, screens, copyButtons, stars, status, usd, price };
})();
