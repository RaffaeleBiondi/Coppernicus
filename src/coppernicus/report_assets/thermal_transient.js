// The thermal transient's page (report.write_thermal_transient_report): the curves of every timeline, the
// slider over the saved maps, and one target compared across the timelines. It reads the page's own data
// (#tt-data), offline, and draws with the plot frame of si_plots.js, which comes before it in the page.
(() => {
  "use strict";
  const P = globalThis.CoppernicusPlots;

  // pure (no DOM: tests/test_thermal_transient_report.py runs these in node) ----------------------

  async function inflate(text) {                // base64 of zlib -> bytes
    const bin = atob(text), u8 = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    const stream = new Blob([u8]).stream().pipeThrough(new DecompressionStream("deflate"));
    return new Uint8Array(await new Response(stream).arrayBuffer());
  }
  // report.encode undone: high bytes then low bytes of row-wise differences -> the 16-bit codes
  function undelta(raw, rows, cols) {
    const n = rows * cols, out = new Uint16Array(n);
    if (raw.length !== 2 * n) throw new Error(`${raw.length} bytes of data, not ${2 * n}`);
    for (let r = 0; r < rows; r++) {
      let acc = 0;
      for (let i = r * cols; i < (r + 1) * cols; i++) { acc = (acc + ((raw[i] << 8) | raw[n + i])) & 0xffff; out[i] = acc; }
    }
    return out;
  }
  const valueOf = (code, scale) => (code ? scale.lo + (code - 1) * scale.step : null);      // 0: no value
  // One row of a decoded table as values, null where there is none.
  function rowValues(codes, row, cols, scale) {
    const out = new Array(cols);
    for (let i = 0; i < cols; i++) out[i] = valueOf(codes[row * cols + i], scale);
    return out;
  }
  function stepAt(steps, t) {                   // the timeline step holding t (at a change, the one that ends)
    for (const s of steps) if (t <= s.t1) return s;
    return steps.length ? steps[steps.length - 1] : null;
  }
  const stateName = (s) => (s && s.state !== null ? s.state : "no heat");
  // The steps in view as bands at least `least` wide (in seconds): shorter neighbours are merged into one band
  // of several states, so the count is bounded by the width of the plot.
  function stateBands(steps, x0, x1, least) {
    const out = [];
    let few = null;                             // the band of merged short steps still open
    for (let k = 0; k < steps.length; k++) {
      const a = Math.max(steps[k].t0, x0), b = Math.min(steps[k].t1, x1);
      if (b <= a) continue;
      if (b - a >= least) { few = null; out.push({ t0: a, t1: b, name: stateName(steps[k]), off: steps[k].state === null }); continue; }
      if (few && few.t1 - few.t0 < least) { few.t1 = b; few.name = "several states"; few.off = false; }
      else { few = { t0: a, t1: b, name: stateName(steps[k]), off: steps[k].state === null }; out.push(few); }
    }
    return out;
  }
  // The sample nearest to the pointer (xd, yd in data units; sx, sy pixels per unit) over the series given
  // ({t, v, label}); a series that has ended before xd is left out.
  function nearestSeries(series, xd, yd, sx, sy) {
    let best = null;
    for (const s of series) {
      const n = s.t.length;
      if (!n || (xd - s.t[n - 1]) * sx > 8) continue;
      const i = P.nearestIndex(s.t, xd);
      if (s.v[i] === null) continue;
      const d = Math.hypot((s.t[i] - xd) * sx, (s.v[i] - yd) * sy);
      if (!best || d < best.dist) best = { series: s, index: i, dist: d };
    }
    return best;
  }
  function samplesInView(t, x0, x1) {           // [first, last] index to draw: the view and one sample more
    if (!t.length) return [0, -1];
    return [Math.max(0, P.nearestIndex(t, x0) - 1), Math.min(t.length - 1, P.nearestIndex(t, x1) + 1)];
  }
  // The user's limits on a target ("board", or a part's name or reference) in the timelines named.
  function limitsOn(limits, target, timelines) {
    const names = target.kind === "board" ? ["board"] : target.kind === "part" ? [target.name, target.ref] : [];
    const seen = new Set();
    return limits.filter((v) => {
      if (v.limit_c === null || v.limit_c === undefined) return false;
      if (!names.includes(v.target) || !timelines.includes(v.timeline) || seen.has(v.limit_c)) return false;
      seen.add(v.limit_c);
      return true;
    }).map((v) => v.limit_c);
  }
  // The text row of each limit outside the plot, from its edge inwards, so that no two are on one line: the
  // highest first above it, the lowest first below it; 0 for one inside.
  function limitRows(values, y0, y1) {
    const above = values.filter((v) => v > y1).sort((a, b) => b - a), below = values.filter((v) => v < y0).sort((a, b) => a - b);
    return values.map((v) => (v > y1 ? above.indexOf(v) : v < y0 ? below.indexOf(v) : 0));
  }
  function cellAt(grid, x, y) {                 // the cell holding (x, y) mm, or -1 off the grid
    const j = Math.floor((x - grid.x0) / grid.cell), i = Math.floor((y - grid.y0) / grid.cell);
    return i >= 0 && j >= 0 && i < grid.ny && j < grid.nx ? i * grid.nx + j : -1;
  }
  const degrees = (v) => (v === null || v === undefined ? "–" : `${v.toFixed(2)} °C`);
  const seconds = (t) => `${P.fmtNum(t, 6)} s`;
  // end pure

  globalThis.CoppernicusThermal = { inflate, undelta, valueOf, rowValues, stepAt, stateBands, nearestSeries,
    samplesInView, limitsOn, limitRows, cellAt, degrees, seconds };
  if (typeof document === "undefined") return;

  const { el, svgEl, COLORS, DASHES } = P;
  const $ = (id) => document.getElementById(id);
  const button = (text, cls, onClick) => {
    const b = el("button", cls, text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  };
  const styleOf = (i) => ({ color: `var(--s${i % COLORS})`, dash: DASHES[Math.floor(i / COLORS) % DASHES.length] });
  function swatch(style) {
    const s = el("span", "swatch");
    s.style.borderTopColor = style.color;
    if (style.dash) s.style.borderTopStyle = style.dash === DASHES[1] ? "dashed" : "dotted";
    return s;
  }

  // A plot of temperature curves over time. cfg: {name, tMax, bounds, series() -> [{t, v, label, color, dash}],
  // steps (or null), limits() -> [[°C, whose]], instant() -> s or null, extra(t) -> text, onPick(t) (or null), hint}
  function curvePlot(host, cfg) {
    const read = el("p", "siplot-read", cfg.hint);
    let geometry = null, at = null, down = null;    // at: the instant the keyboard reads
    const readAt = (t) => {                         // every curve shown, at its sample nearest to t
      const s = cfg.steps && stepAt(cfg.steps, t);
      const values = [];
      for (const c of cfg.series()) {
        if (c.t[c.t.length - 1] < t - 1e-9) continue;
        values.push(`${c.label} ${degrees(c.v[P.nearestIndex(c.t, t)])}`);
      }
      return `t = ${seconds(t)}${s ? ` (${stateName(s)})` : ""}: ${values.join(", ") || "no curve shown"}${cfg.extra ? cfg.extra(t) : ""}`;
    };
    const frame = P.createFrame(host, {
      height: 260, label: cfg.name, xLabel: "time (s)", yLabel: "temperature (°C)", bounds: cfg.bounds,
      xFmt: (v) => P.fmtNum(v, 5), yFmt: (v) => P.fmtNum(v, 5),
      draw(g, X, Y, view, area) {
        geometry = { X, view, area };
        const perPx = (view.x1 - view.x0) / Math.max(1, area.r - area.l);
        if (cfg.steps) {
          stateBands(cfg.steps, view.x0, view.x1, 3 * perPx).forEach((b, k) => {
            const x = X(b.t0), width = X(b.t1) - x;
            const r = svgEl("rect", { class: `state${b.off ? " off" : ""}${k % 2 ? " odd" : ""}`, x, y: area.b - 15, width, height: 15 }, g);
            svgEl("title", {}, r).textContent = b.name;
            if (b.t0 > view.x0) svgEl("line", { class: "change", x1: x, x2: x, y1: area.t, y2: area.b }, g);
            if (width > 6.5 * b.name.length + 6) svgEl("text", { class: "state-name", x: x + width / 2, y: area.b - 4, "text-anchor": "middle" }, g).textContent = b.name;
          });
        }
        const limits = cfg.limits(), rows = limitRows(limits.map(([v]) => v), view.y0, view.y1);
        limits.forEach(([v, whose], k) => {
          const y = Y(v), out = v > view.y1 ? "above the plot" : v < view.y0 ? "below the plot" : "";
          if (!out) svgEl("line", { class: "th", x1: area.l, x2: area.r, y1: y, y2: y }, g);
          const ty = !out ? Math.max(area.t + 11, y - 3) : v > view.y1 ? area.t + 11 + 13 * rows[k] : area.b - 19 - 13 * rows[k];
          svgEl("text", { class: "th", x: area.r - 4, y: ty, "text-anchor": "end" }, g).textContent = `limit ${P.fmtNum(v)} °C, ${whose}${out ? ` (${out})` : ""}`;
        });
        for (const c of cfg.series()) {
          const [a, b] = samplesInView(c.t, view.x0, view.x1);
          let d = "", pen = false;
          for (let k = a; k <= b; k++) {
            if (c.v[k] === null) { pen = false; continue; }
            d += `${pen ? "L" : "M"}${X(c.t[k]).toFixed(2)},${Y(c.v[k]).toFixed(2)}`;
            pen = true;
          }
          const path = svgEl("path", { class: "curve", d, stroke: c.color }, g);
          if (c.dash) path.setAttribute("stroke-dasharray", c.dash);
        }
        const t = cfg.instant();
        if (t !== null && t >= view.x0 && t <= view.x1) {
          const x = X(t), end = x > area.r - 70;
          svgEl("line", { class: "instant", x1: x, x2: x, y1: area.t, y2: area.b }, g);
          svgEl("text", { class: "instant-name", x: x + (end ? -4 : 4), y: area.t + 11, "text-anchor": end ? "end" : "start" }, g).textContent = `map ${seconds(t)}`;
        }
        if (at !== null) svgEl("line", { class: "cross", x1: X(at), x2: X(at), y1: area.t, y2: area.b }, g);
      },
      hit(xd, yd, view, sx, sy) {
        const n = nearestSeries(cfg.series(), xd, yd, sx, sy);
        if (!n) return null;
        const t = n.series.t[n.index], v = n.series.v[n.index], s = cfg.steps && stepAt(cfg.steps, t);
        read.textContent = readAt(t);
        return { x: t, y: v, text: `${n.series.label}: ${degrees(v)} at ${seconds(t)}${s ? `, ${stateName(s)}` : ""}` };
      },
      onText(text) { if (text === null) read.textContent = at === null ? cfg.hint : readAt(at); },
    });
    const box = frame.box;
    const timeAt = (ev) => {                        // the time under the pointer, or null outside the plot area
      const r = box.getBoundingClientRect(), { view, area } = geometry;
      const x = ev.clientX - r.left, y = ev.clientY - r.top;
      if (x < area.l || x > area.r || y < area.t || y > area.b) return null;
      return view.x0 + (x - area.l) / (area.r - area.l) * (view.x1 - view.x0);
    };
    if (cfg.onPick) {
      box.addEventListener("pointerdown", (ev) => { down = [ev.clientX, ev.clientY]; });
      box.addEventListener("click", (ev) => {
        const moved = down ? Math.hypot(ev.clientX - down[0], ev.clientY - down[1]) : 0, t = timeAt(ev);
        if (moved < 4 && t !== null) cfg.onPick(t);
      });
    }
    box.tabIndex = 0;
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", `${cfg.name}. Left and Right move the readout, plus and minus zoom in time, 0 resets`
      + (cfg.onPick ? ", Enter shows the nearest saved map" : ""));
    box.addEventListener("blur", () => { if (at !== null) { at = null; read.setAttribute("aria-live", "off"); read.textContent = cfg.hint; frame.render(); } });
    box.addEventListener("keydown", (ev) => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const v = frame.view(), span = v.x1 - v.x0;
      if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
        const move = (ev.key === "ArrowLeft" ? -1 : 1) * span / (ev.shiftKey ? 20 : 100);
        at = Math.min(cfg.tMax, Math.max(0, at === null ? (v.x0 + v.x1) / 2 : at + move));
        const s = cfg.series()[0];
        const t = s ? s.t[P.nearestIndex(s.t, at)] : at;          // on a sample, when that still moves the readout
        if (Math.abs(t - at) < Math.abs(move) / 2) at = t;
        const shift = at < v.x0 ? at - v.x0 : at > v.x1 ? at - v.x1 : 0;
        frame.setView({ ...v, x0: v.x0 + shift, x1: v.x1 + shift });
        read.setAttribute("aria-live", "polite");
        read.textContent = readAt(at);
      } else if (ev.key === "+" || ev.key === "=" || ev.key === "-") {
        const fx = at === null ? 0.5 : Math.min(1, Math.max(0, (at - v.x0) / span));
        const z = P.zoomAbout(v, fx, 0.5, ev.key === "-" ? 1.25 : 0.8);
        frame.setView({ ...v, x0: z.x0, x1: z.x1 });
      } else if (ev.key === "0") frame.reset();
      else if (ev.key === "Enter" && cfg.onPick) cfg.onPick(at === null ? (v.x0 + v.x1) / 2 : at);
      else return;
      ev.preventDefault();
    });
    return { frame, read };
  }

  const HINT = "Point at a curve for its value; this line then gives every curve shown at that time. Drag a box to zoom, "
    + "Ctrl or ⌘ + wheel to zoom about the pointer, double click to reset. Keys: ← → + − 0.";

  async function build(D) {
    const runs = D.runs, targets = D.targets, plots = [];
    for (const r of runs) {
      const codes = undelta(await inflate(r.curves), D.rows, r.t.length), cache = new Map();
      r.row = (k) => { if (!cache.has(k)) cache.set(k, rowValues(codes, k, r.t.length, D.scale)); return cache.get(k); };
      r.err = r.error ? rowValues(undelta(await inflate(r.error), 1, r.t.length), 0, r.t.length, D.error_scale) : null;
    }
    let mean = false;
    const rowOf = (k) => (mean && targets[k].mean_row !== null ? targets[k].mean_row : k);
    // A part's limit was judged on its hottest cell: no line for it on the curves of the mean.
    function limitsOf(ks, names) {                  // [limit, whose it is], targets with the same one together
      const found = new Map();
      for (const k of ks) {
        if (rowOf(k) !== k) continue;
        for (const v of limitsOn(D.limits, targets[k], names)) found.set(v, [...(found.get(v) || []), targets[k].name]);
      }
      return [...found].map(([v, whose]) => [v, whose.length > 3 ? `${whose.slice(0, 3).join(", ")}…` : whose.join(", ")]);
    }
    const labelOf = (k) => targets[k].name + (targets[k].kind === "part" ? (mean ? " (mean)" : " (max)") : "");
    const shown = new Map();                        // target -> its colour's number, kept while the page is open
    const colours = new Map();
    const show = (k) => { if (!colours.has(k)) colours.set(k, colours.size); shown.set(k, colours.get(k)); };
    D.first.forEach(show);
    const now = { run: 0, k: 0 };                   // the timeline and the saved instant on the maps
    const instant = () => { const s = runs[now.run].saved[now.k]; return s ? s.t : null; };
    const redraw = () => { plots.forEach((p) => p.frame.render()); drawMaps(); };
    const lo = D.range[0], hi = D.range[1], span = (hi - lo) || 1;

    // The curves: a plot per timeline, one legend for them all
    const legend = $("tt-legend"), list = $("tt-list"), boxes = new Map();
    function fillLegend() {
      legend.replaceChildren(button("Reset zoom", "", () => plots.forEach((p) => p.frame.reset())));
      for (const k of new Set([...D.first, ...shown.keys()])) {
        const b = button("", "legend", () => toggle(k, !shown.has(k)));
        b.setAttribute("aria-pressed", String(shown.has(k)));
        b.append(swatch(styleOf(colours.get(k))), document.createTextNode(labelOf(k)));
        b.dataset.target = k;
        legend.appendChild(b);
      }
    }
    function toggle(k, on) {
      const focused = document.activeElement && legend.contains(document.activeElement);
      if (on) show(k); else shown.delete(k);
      if (boxes.has(k)) boxes.get(k).checked = on;
      fillLegend();
      if (focused) { const b = legend.querySelector(`[data-target="${k}"]`); if (b) b.focus(); }
      redraw();
    }
    const parts = targets.map((t, k) => k).filter((k) => targets[k].kind === "part");
    if (parts.length) {
      parts.forEach((k) => {
        const label = el("label"), c = el("input");
        c.type = "checkbox"; c.checked = shown.has(k);
        c.addEventListener("change", () => toggle(k, c.checked));
        label.append(c, document.createTextNode(` ${targets[k].name} (${degrees(targets[k].peak_c)})`));
        boxes.set(k, c);
        list.appendChild(label);
      });
      $("tt-find").addEventListener("input", (ev) => {
        const q = ev.target.value.trim().toLowerCase();
        parts.forEach((k) => { boxes.get(k).parentNode.hidden = !targets[k].name.toLowerCase().includes(q); });
      });
      $("tt-mean").addEventListener("change", (ev) => { mean = ev.target.value === "mean"; fillLegend(); fillCompare(); redraw(); });
    }
    fillLegend();
    const errorText = (r) => (t) => {
      const i = P.nearestIndex(r.t, t), e = r.err && r.err[i];
      return e === null || e === undefined ? "" : `. Time-step error at this time, anywhere on the board: ${e >= 0.01 ? "about " + degrees(e) : "under 0.01 °C"}`;
    };
    runs.forEach((r, ri) => {
      const host = el("div");
      host.append(el("div", "siplot-title", r.name));
      $("tt-curves").appendChild(host);
      const plot = curvePlot(host, {
        name: `Temperature over time, ${r.name}`, tMax: r.t[r.t.length - 1], steps: r.steps, hint: HINT,
        bounds: { x0: 0, x1: r.t[r.t.length - 1], y0: lo - span * 0.12, y1: hi + span * 0.06 },
        series: () => [...shown].map(([k, c]) => ({ t: r.t, v: r.row(rowOf(k)), label: labelOf(k), ...styleOf(c) })),
        limits: () => limitsOf(shown.keys(), [r.name]),
        instant: () => (ri === now.run ? instant() : null), extra: errorText(r),
        onPick: r.saved.length ? (t) => pick(ri, P.nearestIndex(r.saved.map((s) => s.t), t)) : null,
      });
      host.appendChild(plot.read);
      plots.push(plot);
    });

    // One target across the timelines
    let compared = D.first[0], fillCompare = () => {};
    if (runs.length > 1) {
      const pickTarget = $("tt-target"), bar = $("tt-runs"), on = new Set(runs.map((r, i) => i));
      targets.forEach((t, k) => { const o = el("option", "", t.name); o.value = k; pickTarget.appendChild(o); });
      pickTarget.value = compared;
      pickTarget.addEventListener("change", () => { compared = Number(pickTarget.value); fillCompare(); plot.frame.render(); });
      runs.forEach((r, i) => {
        const b = button("", "legend", () => {
          if (on.has(i)) on.delete(i); else on.add(i);
          b.setAttribute("aria-pressed", String(on.has(i)));
          plot.frame.render();
        });
        b.setAttribute("aria-pressed", "true");
        b.append(swatch(styleOf(i)), document.createTextNode(r.name));
        bar.appendChild(b);
      });
      const [, tMax] = P.finiteRange(runs.map((r) => [r.t[r.t.length - 1]]));
      const plot = curvePlot($("tt-compare"), {
        name: "The same target in every timeline", tMax, steps: null, hint: HINT,
        bounds: { x0: 0, x1: tMax, y0: lo - span * 0.06, y1: hi + span * 0.06 },
        series: () => [...on].sort((a, b) => a - b).map((i) => ({ t: runs[i].t, v: runs[i].row(rowOf(compared)), label: runs[i].name, ...styleOf(i) })),
        limits: () => limitsOf([compared], [...on].map((i) => runs[i].name)),
        instant,
      });
      $("tt-compare").appendChild(plot.read);
      bar.prepend(button("Reset zoom", "", () => plot.frame.reset()));
      plots.push(plot);
      fillCompare = () => {
        $("tt-compared").textContent = labelOf(compared);
        $("tt-compare-rows").replaceChildren(...runs.map((r) => {
          const [max, at, end] = r.stats[rowOf(compared)], tr = el("tr");
          tr.append(el("td", "", r.name), el("td", "num", degrees(max)), el("td", "num", seconds(at)), el("td", "num", degrees(end)));
          return tr;
        }));
      };
      fillCompare();
    }

    // The maps
    const G = D.grid, slider = $("tt-slider"), views = [], decoded = new Map();
    let wanted = 0;
    const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    function codesOf(run, k, m) {
      const key = `${run}:${k}:${m}`;
      if (!decoded.has(key)) {
        decoded.set(key, inflate(runs[run].saved[k].maps[m].t).then((raw) => undelta(raw, G.ny, G.nx)));
        if (decoded.size > 48) decoded.delete(decoded.keys().next().value);
      }
      return decoded.get(key);
    }
    function paint(v, codes, run, k) {
      const m = runs[run].saved[k].maps[v.m], canvas = v.canvas, ctx = canvas.getContext("2d");
      v.codes = codes;
      const w = Math.max(200, v.host.clientWidth - 2), s = Math.min(w / (G.nx * G.cell), 460 / (G.ny * G.cell));
      const dpr = Math.min(window.devicePixelRatio || 1, 2), cw = G.nx * G.cell * s, ch = G.ny * G.cell * s;
      canvas.width = Math.max(1, Math.round(cw * dpr)); canvas.height = Math.max(1, Math.round(ch * dpr));
      canvas.style.width = `${cw}px`; canvas.style.height = `${ch}px`;
      const small = document.createElement("canvas");
      small.width = G.nx; small.height = G.ny;
      const img = small.getContext("2d").createImageData(G.nx, G.ny), f = 255 / Math.max(D.map_range[1] - D.map_range[0], 1e-9);
      for (let i = 0; i < codes.length; i++) {
        if (!codes[i]) continue;
        const c = D.cmap[Math.max(0, Math.min(255, Math.round((valueOf(codes[i], D.scale) - D.map_range[0]) * f)))];
        img.data[4 * i] = c >> 16; img.data[4 * i + 1] = (c >> 8) & 255; img.data[4 * i + 2] = c & 255; img.data[4 * i + 3] = 255;
      }
      small.getContext("2d").putImageData(img, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(small, 0, 0, cw, ch);
      const px = (x) => (x - G.x0) * s, py = (y) => (y - G.y0) * s;
      ctx.strokeStyle = cssVar("--fg"); ctx.lineWidth = 1;
      for (const ring of D.outline) {
        ctx.beginPath();
        ring.forEach(([x, y], i) => { if (i) ctx.lineTo(px(x), py(y)); else ctx.moveTo(px(x), py(y)); });
        ctx.closePath(); ctx.stroke();
      }
      const mark = (x, y, name, ring) => {          // black on white: readable on every colour of the scale
        ctx.font = "600 11px system-ui, sans-serif"; ctx.lineJoin = "round";
        ctx.beginPath();
        if (ring) ctx.arc(px(x), py(y), 4, 0, 2 * Math.PI);
        else { ctx.moveTo(px(x) - 5, py(y)); ctx.lineTo(px(x) + 5, py(y)); ctx.moveTo(px(x), py(y) - 5); ctx.lineTo(px(x), py(y) + 5); }
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 4; ctx.stroke();
        ctx.strokeStyle = "#000"; ctx.lineWidth = 1.5; ctx.stroke();
        const right = px(x) + 9 + ctx.measureText(name).width > cw;
        ctx.textAlign = right ? "right" : "left";
        const tx = px(x) + (right ? -8 : 8), ty = Math.max(11, py(y) - 5);
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 3; ctx.strokeText(name, tx, ty);
        ctx.fillStyle = "#000"; ctx.fillText(name, tx, ty);
      };
      for (const k2 of shown.keys()) if (targets[k2].layer === m.layer) mark(targets[k2].x, targets[k2].y, targets[k2].name, true);
      mark(m.hot[0], m.hot[1], "hottest", false);
      canvas.setAttribute("aria-label", `Temperature map of ${m.layer} at ${seconds(runs[run].saved[k].t)}. The arrow keys read its cells`);
      v.caption.textContent = `${m.layer}: hottest ${degrees(m.hot[2])} at (${m.hot[0].toFixed(1)}, ${m.hot[1].toFixed(1)}) mm`;
    }
    async function renderMaps() {
      const { run, k } = now, ticket = ++wanted;
      if (!views.length || !runs[run].saved[k]) return;
      const all = await Promise.all(views.map((v) => codesOf(run, k, v.m)));
      if (ticket === wanted) views.forEach((v, i) => paint(v, all[i], run, k));   // a later request draws instead
    }
    function drawMaps() { renderMaps().catch(mapFailed); }
    function mapFailed(e) { $("tt-map-read").textContent = `The maps could not be drawn: ${e && e.message ? e.message : e}`; }
    function pick(run, k) {
      const r = runs[run], s = r.saved[k], before = now.run;
      now.run = run; now.k = k;
      if (s && slider) {
        $("tt-run").value = run;
        slider.max = r.saved.length - 1; slider.value = k; slider.disabled = r.saved.length < 2;
        const text = `t = ${seconds(s.t)} (${stateName(stepAt(r.steps, s.t))})`;
        slider.setAttribute("aria-valuetext", text);
        $("tt-time").textContent = text;
        $("tt-map-read").textContent = MAP_HINT;
      }
      plots.forEach((p, i) => { if (i === before || i === run || i >= runs.length) p.frame.render(); });   // the instant's line moves
      drawMaps();
    }
    const MAP_HINT = "Point at a map for the temperature of its cell; the arrow keys do the same on a map in focus.";
    if (slider) {
      const layers = runs.find((r) => r.saved.length).saved[0].maps;
      layers.forEach((m, i) => {
        const host = el("figure", "tt-map"), canvas = el("canvas"), caption = el("figcaption"), tip = el("div", "siplot-tip");
        const v = { m: i, host, canvas, caption, codes: null, cell: -1 };
        tip.hidden = true;
        canvas.tabIndex = 0; canvas.setAttribute("role", "img");
        host.append(caption, canvas, tip);
        $("tt-maps").appendChild(host);
        const readCell = (c) => {
          const s = runs[now.run].saved[now.k], t = v.codes && c >= 0 ? valueOf(v.codes[c], D.scale) : null;
          v.cell = c;
          if (t === null) { tip.hidden = true; $("tt-map-read").textContent = c < 0 ? MAP_HINT : "Outside the board."; return; }
          const x = G.x0 + (c % G.nx + 0.5) * G.cell, y = G.y0 + (Math.floor(c / G.nx) + 0.5) * G.cell;
          const at = `(${x.toFixed(1)}, ${y.toFixed(1)}) mm`;
          tip.textContent = `${degrees(t)} at ${at}`;
          tip.hidden = false;
          const k = canvas.clientWidth / (G.nx * G.cell), left = canvas.offsetLeft + (x - G.x0) * k, top = canvas.offsetTop + (y - G.y0) * k;
          tip.style.left = `${left + 14 + tip.offsetWidth > host.clientWidth ? Math.max(0, left - 14 - tip.offsetWidth) : left + 14}px`;
          tip.style.top = `${top + 10}px`;
          $("tt-map-read").textContent = `${m.layer}, ${at}: ${degrees(t)} at ${seconds(s.t)}, ${runs[now.run].name}`;
        };
        canvas.addEventListener("pointermove", (ev) => {
          const b = canvas.getBoundingClientRect(), k = G.nx * G.cell / canvas.clientWidth;
          readCell(cellAt(G, G.x0 + (ev.clientX - b.left - canvas.clientLeft) * k, G.y0 + (ev.clientY - b.top - canvas.clientTop) * k));
        });
        canvas.addEventListener("pointerleave", () => readCell(-1));
        canvas.addEventListener("blur", () => readCell(-1));
        canvas.addEventListener("keydown", (ev) => {
          const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[ev.key];
          if (!move) return;
          ev.preventDefault();
          const hot = runs[now.run].saved[now.k].maps[i].hot, from = v.cell >= 0 ? v.cell : cellAt(G, hot[0], hot[1]);
          const n = ev.shiftKey ? 10 : 1, first = v.cell < 0;       // the first key reads the hottest cell
          const x = Math.min(G.nx - 1, Math.max(0, from % G.nx + (first ? 0 : move[0] * n)));
          const y = Math.min(G.ny - 1, Math.max(0, Math.floor(from / G.nx) + (first ? 0 : move[1] * n)));
          readCell(y * G.nx + x);
        });
        views.push(v);
      });
      const pickRun = $("tt-run");
      runs.forEach((r, i) => { const o = el("option", "", r.name); o.value = i; o.disabled = !r.saved.length; pickRun.appendChild(o); });
      pickRun.addEventListener("change", () => {     // the instant nearest to the one on show
        const i = Number(pickRun.value), t = instant();
        pick(i, P.nearestIndex(runs[i].saved.map((s) => s.t), t === null ? 0 : t));
      });
      slider.addEventListener("input", () => pick(now.run, Number(slider.value)));
      const ramp = [];
      for (let i = 0; i <= 16; i++) ramp.push(`#${D.cmap[Math.min(255, i * 16)].toString(16).padStart(6, "0")} ${(i * 100 / 16).toFixed(1)}%`);
      $("tt-ramp").style.background = `linear-gradient(to right, ${ramp.join(", ")})`;
      document.addEventListener("coppernicus-theme", () => drawMaps());
      if (typeof ResizeObserver !== "undefined") {
        let last = $("tt-maps").clientWidth;
        new ResizeObserver(() => { const w = $("tt-maps").clientWidth; if (w && Math.abs(w - last) > 1) { last = w; drawMaps(); } }).observe($("tt-maps"));
      }
      const start = runs.findIndex((r) => r.saved.length);
      // Opens on the hottest saved map of the first timeline that has any
      let k = 0;
      runs[start].saved.forEach((s, i) => { if (s.peak_c > runs[start].saved[k].peak_c) k = i; });
      pick(start, k);
    }
  }

  function start() {
    const failed = (e) => { const p = $("tt-status"); p.hidden = false; p.className = "fail"; p.textContent = `The plots could not be drawn: ${e && e.message ? e.message : e}. The tables hold the numbers.`; };
    if (typeof DecompressionStream === "undefined") { failed("this browser cannot decompress them (no DecompressionStream); use a current one"); return; }
    try { build(JSON.parse($("tt-data").textContent)).catch(failed); } catch (e) { failed(e); }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
