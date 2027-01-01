/* The page's background: a liquidation heatmap. Every band is real: a price where
   large positions that are open now would be closed, lit by how much money sits there.
   The line through it is the coin's real hourly price. */
(function () {
  'use strict';
  const RAMP = [[0, [19, 16, 74]], [.2, [44, 36, 140]], [.42, [30, 82, 172]], [.62, [18, 134, 152]], [.8, [60, 172, 124]], [1, [226, 198, 92]]];
  const colour = (t) => {
    for (let i = 1; i < RAMP.length; i++) if (t <= RAMP[i][0]) {
      const [a, A] = RAMP[i - 1], [b, B] = RAMP[i], k = (t - a) / (b - a);
      return A.map((v, n) => Math.round(v + (B[n] - v) * k));
    }
    return RAMP[RAMP.length - 1][1];
  };
  const DAY = 864e5, cache = { BTC: window.HD_CANDLES };
  const load = (coin) => HD.post({ type: 'candleSnapshot', req: { coin, interval: '1h', startTime: Date.now() - 14 * DAY, endTime: Date.now() } })
    .then((d) => { if (d.length) cache[coin] = d.map((c) => [c.t, +c.o, +c.h, +c.l, +c.c]); });

  HD.heat = function (root, { pick, name, candles = true, bands = true, up = '#f3f4ff', down = '#f08ba2', money = '#f2d566' } = {}) {
    const cv = document.createElement('canvas'), column = document.createElement('canvas'), tip = document.createElement('p'), ctx = cv.getContext('2d');
    cv.setAttribute('aria-hidden', 'true'); tip.className = 'heat-tip'; tip.hidden = true; root.append(cv, tip);
    let coin = 'BTC', wanted = coin, W, H, lo, hi, levels = [], pointer = null, drawn = 0;
    const y = (p) => H - (p - lo) / (hi - lo) * H;
    const font = (w, s) => `${w} ${s}px Onest, system-ui, sans-serif`;

    // Heat: money at each price, spread a little, as one column of colour.
    function paintBands() {
      const rows = Math.round(H), heat = new Float32Array(rows), sd = H / 95;
      levels.forEach((p) => {
        const c = y(p.l), amp = Math.sqrt(p.usd), far = sd * 9;
        for (let i = Math.max(0, Math.floor(c - far)); i < Math.min(rows, c + far); i++) heat[i] += amp * (Math.exp(-((i - c) ** 2) / (2 * sd * sd)) * .76 + Math.exp(-((i - c) ** 2) / (18 * sd * sd)) * .24);
      });
      const max = Math.max(...heat, 1), strip = new ImageData(1, rows);
      for (let i = 0; i < rows; i++) strip.data.set([...colour(Math.min(1, heat[i] / max)), 255], i * 4);
      column.width = 1; column.height = rows; column.getContext('2d').putImageData(strip, 0, 0);
      ctx.drawImage(column, 0, 0, W, H);
    }
    function draw() {
      W = root.clientWidth; H = root.clientHeight; if (!W || !H) return;
      const dpr = Math.min(devicePixelRatio || 1, 2), narrow = W <= 960, phone = W < 720;
      if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const px = HD.state.prices[coin]; lo = px * .74; hi = px * 1.24;
      levels = HD.positions(coin).filter((p) => p.l > lo && p.l < hi);

      ctx.clearRect(0, 0, W, H);
      if (bands) paintBands(); else levels.slice(0, 7).forEach((p) => { ctx.fillStyle = 'rgba(190,200,255,.2)'; ctx.fillRect(0, Math.round(y(p.l)), W, 1); });

      if (candles) {
        const data = cache[coin] || [], right = narrow ? 146 : Math.max(150, (W - 1200) / 2 + 30), room = W - right;
        // On a wide screen the line starts beside the headline, never behind it.
        const left = narrow ? 16 : Math.max(W * .49, (W - 1200) / 2 + 590);
        const step = phone ? 6 : 4, n = Math.ceil(data.length / step), w = (room - left) / Math.max(n, 1);
        for (let i = 0; i < n; i++) {
          const g = data.slice(i * step, i * step + step); if (!g.length) continue;
          const o = g[0][1], last = i === n - 1, c = last ? px : g[g.length - 1][4];
          const h = Math.max(...g.map((k) => k[2]), c), l = Math.min(...g.map((k) => k[3]), c), cx = left + i * w + w / 2;
          ctx.fillStyle = c >= o ? up : down;
          ctx.fillRect(cx - .6, y(h), 1.2, Math.max(1, y(l) - y(h)));
          ctx.fillRect(cx - w * .34, Math.min(y(o), y(c)), w * .68, Math.max(1.5, Math.abs(y(o) - y(c))));
        }
        {
          // The biggest levels, named at the right edge.
          const used = [y(px)]; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
          levels.slice(0, 7).forEach((p) => {
            const at = y(p.l); if (at < (narrow ? 14 : 90) || at > H - (narrow ? 14 : 110) || used.some((u) => Math.abs(u - at) < 26)) return;
            used.push(at); ctx.fillStyle = '#0c0b3a'; ctx.globalAlpha = .82; ctx.beginPath(); ctx.roundRect(room + 12, at - 12, 126, 24, 12); ctx.fill(); ctx.globalAlpha = 1;
            ctx.fillStyle = '#fff'; ctx.font = font(600, 13); ctx.fillText(HD.price(p.l), room + 23, at + .5);
            ctx.fillStyle = money; ctx.textAlign = 'right'; ctx.fillText(`$${Math.round(p.usd / 1e6)}M`, room + 127, at + .5); ctx.textAlign = 'left';
          });
          ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.roundRect(room + 12, y(px) - 15, 126, 30, 15); ctx.fill();
          ctx.fillStyle = '#13104a'; ctx.font = font(700, 14); ctx.textAlign = 'center'; ctx.fillText(`${coin} ${HD.price(px)}`, room + 75, y(px) + .5);
        }
      }
      if (pointer && candles) {
        const p = lo + (H - pointer.y) / H * (hi - lo), near = levels.filter((q) => Math.abs(q.l / p - 1) < .006), sum = near.reduce((t, q) => t + q.usd, 0);
        ctx.fillStyle = 'rgba(255,255,255,.55)'; ctx.fillRect(0, pointer.y - .5, W, 1);
        tip.textContent = `${HD.price(p)}: ${sum ? HD.usd(sum) + ' liquidated around here' : 'no large position'}`;
        tip.style.transform = `translate(${Math.min(pointer.x + 16, W - 300)}px,${pointer.y - 44}px)`;
      }
      tip.hidden = !pointer; drawn = Date.now();
    }
    let queued = false;
    const ask = () => { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; draw(); }); } };
    if (candles && matchMedia('(hover:hover)').matches) {
      const host = root.parentElement;
      host.addEventListener('pointermove', (e) => { const b = root.getBoundingClientRect(); pointer = e.target.closest('button,a,h1,p') ? null : { x: e.clientX - b.left, y: e.clientY - b.top }; ask(); });
      host.addEventListener('pointerleave', () => { pointer = null; ask(); });
    }
    if (pick) ['BTC', 'ETH', 'HYPE'].forEach((c) => {
      const b = document.createElement('button'); b.type = 'button'; b.textContent = c; b.setAttribute('aria-pressed', String(c === coin));
      b.onclick = async () => {
        wanted = c;
        if (!cache[c]) await load(c).catch(() => {});
        if (wanted !== c) return;          // a later click won
        coin = c; name.textContent = c; pick.querySelectorAll('button').forEach((n) => n.setAttribute('aria-pressed', String(n === b))); ask();
      };
      pick.append(b);
    });
    // The background does not need every tick: once every five seconds is plenty.
    HD.on(() => { if (Date.now() - drawn > 5000 || HD.state.at !== draw.at) { draw.at = HD.state.at; ask(); } });
    new ResizeObserver(ask).observe(root);
    if (candles) load('BTC').then(ask).catch(() => {});
    document.fonts.ready.then(ask); ask();
  };
})();
