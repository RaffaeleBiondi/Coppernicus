// The signal-integrity pages' plots: waveforms (per probe, corners or runs overlaid) and the Z0 profile
// (per route). Drawn as SVG from the data the page holds (the JSON script of each
// figure.siplot), in the page's theme (CSS variables), offline, with no library. Point at a curve for the
// time and voltage of its nearest sample (or, on the Z0 profile, the position, Z0 with its estimate and the
// section); drag a box to zoom both axes, Ctrl or Cmd with the wheel to zoom about the pointer, the Reset
// button or a double click to go back.
(() => {
  "use strict";

  // pure (no DOM: tests/test_si_plots.py runs this block in node) --------------------------------

  function niceTicks(lo, hi, target) {          // about `target` round values in [lo, hi]
    const span = hi - lo;
    if (!(span > 0) || !isFinite(span)) return [lo];
    const rough = span / (target || 6), mag = Math.pow(10, Math.floor(Math.log10(rough))), r = rough / mag;
    const step = (r < 1.5 ? 1 : r < 3 ? 2 : r < 7 ? 5 : 10) * mag;
    const out = [];
    for (let k = Math.ceil(lo / step - 1e-9), v; (v = k * step) <= hi + step * 1e-9; k++) {
      out.push(Number(v.toPrecision(12)));
    }
    return out;
  }
  function fmtNum(v, digits) {                  // 4 significant digits, no exponent for ordinary values
    if (v === null || v === undefined || !isFinite(v)) return "–";
    if (v === 0) return "0";
    const a = Math.abs(v), d = digits || 4;
    if (a >= 1e6 || a < 1e-4) return v.toExponential(d - 1);
    return String(Number(v.toPrecision(d)));
  }
  function timeUnit(spanS) {                    // the unit that shows a span of seconds as 1 to 1000
    const units = [[1, "s"], [1e-3, "ms"], [1e-6, "µs"], [1e-9, "ns"], [1e-12, "ps"]];
    for (const [scale, name] of units) if (spanS >= scale) return { scale, unit: name };
    return { scale: 1e-12, unit: "ps" };
  }
  function nearestIndex(xs, x) {                // xs ascending: the index of the sample nearest to x
    let lo = 0, hi = xs.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] <= x) lo = m; else hi = m; }
    return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
  }
  // The sample nearest to the pointer (xd, yd in data units; sx, sy pixels per data unit) over the curves
  // whose `on` is not false: {curve, index, dist (pixels)} or null.
  function nearestSample(curves, pin, xd, yd, sx, sy) {
    let best = null;
    for (const c of curves) {
      const v = c.v[pin];
      if (c.on === false || !v || !c.t.length) continue;
      const i0 = nearestIndex(c.t, xd);
      for (let i = Math.max(0, i0 - 1); i <= Math.min(c.t.length - 1, i0 + 1); i++) {
        if (v[i] === null || c.t[i] === null) continue;
        const d = Math.hypot((c.t[i] - xd) * sx, (v[i] - yd) * sy);
        if (!best || d < best.dist) best = { curve: c, index: i, dist: d };
      }
    }
    return best;
  }
  function zoomAbout(view, fx, fy, k) {         // k < 1 zooms in; fx, fy in 0..1 of the plot area
    const w = (view.x1 - view.x0) * k, h = (view.y1 - view.y0) * k;
    const x0 = view.x0 + (view.x1 - view.x0) * fx - w * fx, y0 = view.y0 + (view.y1 - view.y0) * (1 - fy) - h * (1 - fy);
    return { x0, x1: x0 + w, y0, y1: y0 + h };
  }
  function sectionAt(sections, x) {             // the section holding position x (the later one at a joint)
    let hit = null;
    for (const s of sections) if (x >= s.start_mm && x <= s.end_mm) hit = s;
    return hit;
  }
  function z0Text(s, name) {                    // an impedance profile's readout of a section
    const q = name || "Z0";
    if (s.z_ohm === null || s.z_ohm === undefined) return `no ${q}: no reference under this section`;
    if (s.z_error_ohm !== undefined) {          // a pair's Zdiff or Zcm: the error in ohm, no extraction target
      const e = s.z_error_ohm === null ? " (no error estimate)" : ` ± ${fmtNum(s.z_error_ohm)} Ω`;
      const judged = s.verdict === "unjudged" ? "" : "; verdict " + String(s.verdict).replace(/_/g, " ");
      return `${q} ${fmtNum(s.z_ohm)} Ω${e}${s.estimate_reliable ? "" : ", error not reliable"}; section ${s.layer}, `
        + `${fmtNum(s.width_mm, 3)} mm wide${s.gap_mm === null ? "" : ", gap " + fmtNum(s.gap_mm, 3) + " mm"}, `
        + `${fmtNum(s.start_mm, 5)} to ${fmtNum(s.end_mm, 5)} mm${judged}`;
    }
    const band = s.z_low_ohm !== null && s.z_low_ohm !== undefined
      ? `${fmtNum(s.z_ohm)} Ω ± ${fmtNum(s.estimate_pct, 3)} % (${fmtNum(s.z_low_ohm)} to ${fmtNum(s.z_high_ohm)} Ω)`
      : `${fmtNum(s.z_ohm)} Ω (no estimate)`;
    const rel = s.estimate_reliable === false ? ", estimate not reliable" : "";
    const acc = s.accuracy === "within" ? "within the extraction target" : String(s.accuracy || "").replace(/_/g, " ");
    const verdict = String(s.verdict || "").replace(/_/g, " ");
    return `Z0 ${band}${rel}; section ${s.layer}, ${fmtNum(s.width_mm, 3)} mm wide, ${fmtNum(s.start_mm, 5)} to ${fmtNum(s.end_mm, 5)} mm`
      + `${s.net ? ", net " + s.net : ""}; ${acc}${verdict ? "; verdict " + verdict : ""}${s.verdict_reason ? " (" + s.verdict_reason + ")" : ""}`;
  }
  // The lowest and highest finite number over the arrays given (a loop: no spread, which overflows the call
  // stack on long arrays), or null when there is none.
  function finiteRange(arrays) {
    let lo = Infinity, hi = -Infinity;
    for (const a of arrays) {
      for (let k = 0; k < a.length; k++) {
        const v = a[k];
        if (v === null || v === undefined || !isFinite(v)) continue;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    return lo <= hi ? [lo, hi] : null;
  }
  // Each item through build(item); one that throws is handed to fail(item, error) and the rest go on.
  // Returns the number that failed.
  function eachGuarded(items, build, fail) {
    let failed = 0;
    for (const item of items) {
      try { build(item); } catch (e) { failed++; fail(item, e); }
    }
    return failed;
  }
  // [lo, hi] widened by the share f. A flat curve, or one flat but for rounding (a symmetric pair's common
  // mode), gets a span of its own: ticks a rounding apart would never end.
  function pad(lo, hi, f) {
    const size = Math.max(Math.abs(lo), Math.abs(hi), 1);
    const d = hi - lo > size * 1e-9 ? hi - lo : size * 0.1;
    return [lo - d * f, hi + d * f];
  }
  // end pure

  // What the other pages' plots share (thermal_transient.js, which follows this file in its page).
  const shared = globalThis.CoppernicusPlots = { fmtNum, nearestIndex, zoomAbout, finiteRange };

  if (typeof document === "undefined") return;

  const SVGNS = (() => {         // the SVG namespace as the browser parses it (no URL written in the page)
    const d = document.createElement("div");
    d.innerHTML = "<svg></svg>";
    return d.firstChild.namespaceURI;
  })();

  const COLORS = 8, DASHES = ["", "7 3", "2 3"];
  let uid = 0;
  const svgEl = (name, attrs, parent) => {
    const e = document.createElementNS(SVGNS, name);
    for (const k in attrs) {
      if ((k === "stroke" || k === "fill") && String(attrs[k]).startsWith("var(")) e.style[k] = attrs[k];   // a theme colour
      else e.setAttribute(k, attrs[k]);
    }
    if (parent) parent.appendChild(e);
    return e;
  };
  const el = (name, cls, text) => {
    const e = document.createElement(name);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  };

  // One plot: axes, the zoom and the hover. cfg: {height, xLabel, yLabel, bounds {x0,x1,y0,y1}, xFmt, yFmt,
  // draw(g, X, Y, view), hit(xd, yd, view, sx, sy) -> {x, y, text} | null (hover), onText(text)}.
  function createFrame(host, cfg) {
    const M = { l: 58, r: 14, t: 10, b: 36 }, id = `siplot${++uid}`;
    const box = el("div", "siplot-panel"), tip = el("div", "siplot-tip");
    tip.hidden = true;
    box.appendChild(tip);
    host.appendChild(box);
    const initial = { ...cfg.bounds };
    let view = { ...initial }, svg = null, w = 0, h = cfg.height, drag = null, dot = null, cross = null, zoomBox = null;
    const pw = () => w - M.l - M.r, ph = () => h - M.t - M.b;
    const X = (x) => M.l + (x - view.x0) / (view.x1 - view.x0) * pw();
    const Y = (y) => M.t + (1 - (y - view.y0) / (view.y1 - view.y0)) * ph();
    const dataX = (px) => view.x0 + (px - M.l) / pw() * (view.x1 - view.x0);
    const dataY = (py) => view.y0 + (1 - (py - M.t) / ph()) * (view.y1 - view.y0);

    function render() {
      w = Math.max(320, box.clientWidth || 800);
      if (svg) svg.remove();
      svg = svgEl("svg", { viewBox: `0 0 ${w} ${h}`, height: h, role: "img", "aria-label": cfg.label || "plot" });
      box.insertBefore(svg, tip);
      const clip = svgEl("clipPath", { id }, svgEl("defs", {}, svg));
      svgEl("rect", { x: M.l, y: M.t, width: pw(), height: ph() }, clip);
      for (const v of niceTicks(view.x0, view.x1, Math.max(3, Math.round(pw() / 90)))) {
        svgEl("line", { class: "grid", x1: X(v), x2: X(v), y1: M.t, y2: M.t + ph() }, svg);
        svgEl("text", { x: X(v), y: h - M.b + 14, "text-anchor": "middle" }, svg).textContent = cfg.xFmt(v);
      }
      for (const v of niceTicks(view.y0, view.y1, Math.max(3, Math.round(ph() / 40)))) {
        svgEl("line", { class: "grid", x1: M.l, x2: M.l + pw(), y1: Y(v), y2: Y(v) }, svg);
        svgEl("text", { x: M.l - 6, y: Y(v) + 3.5, "text-anchor": "end" }, svg).textContent = cfg.yFmt(v);
      }
      svgEl("text", { x: M.l + pw() / 2, y: h - 5, "text-anchor": "middle" }, svg).textContent = cfg.xLabel;
      const yl = svgEl("text", { x: 12, y: M.t + ph() / 2, "text-anchor": "middle",
        transform: `rotate(-90 12 ${M.t + ph() / 2})` }, svg);
      yl.textContent = cfg.yLabel;
      const g = svgEl("g", { "clip-path": `url(#${id})` }, svg);
      cfg.draw(g, X, Y, view, { l: M.l, r: M.l + pw(), t: M.t, b: M.t + ph() });
      svgEl("rect", { class: "frame", x: M.l, y: M.t, width: pw(), height: ph() }, svg);
      cross = svgEl("line", { class: "cross", y1: M.t, y2: M.t + ph(), visibility: "hidden" }, svg);
      dot = svgEl("circle", { class: "dot", r: 4, visibility: "hidden" }, svg);
      zoomBox = svgEl("rect", { class: "box", visibility: "hidden" }, svg);
      svg.addEventListener("pointermove", onMove);
      svg.addEventListener("pointerdown", onDown);
      svg.addEventListener("pointerup", onUp);
      svg.addEventListener("pointerleave", onLeave);
      svg.addEventListener("dblclick", reset);
      svg.addEventListener("wheel", onWheel, { passive: false });
    }
    function local(ev) {
      const r = svg.getBoundingClientRect(), k = w / (r.width || w);
      return [(ev.clientX - r.left) * k, (ev.clientY - r.top) * k];
    }
    const inside = (px, py) => px >= M.l && px <= M.l + pw() && py >= M.t && py <= M.t + ph();
    function hide() { tip.hidden = true; dot.setAttribute("visibility", "hidden"); cross.setAttribute("visibility", "hidden"); }
    function onMove(ev) {
      const [px, py] = local(ev);
      if (drag) {
        const x = Math.min(drag[0], px), y = Math.min(drag[1], py);
        for (const [k, v] of Object.entries({ x, y, width: Math.abs(px - drag[0]), height: Math.abs(py - drag[1]) })) zoomBox.setAttribute(k, v);
        zoomBox.setAttribute("visibility", "visible");
        return;
      }
      const hit = inside(px, py) ? cfg.hit(dataX(px), dataY(py), view, pw() / (view.x1 - view.x0), ph() / (view.y1 - view.y0)) : null;
      if (!hit) { hide(); cfg.onText(null); return; }
      const hx = X(hit.x);
      cross.setAttribute("x1", hx); cross.setAttribute("x2", hx); cross.setAttribute("visibility", "visible");
      if (hit.y === null || hit.y === undefined) dot.setAttribute("visibility", "hidden");
      else { dot.setAttribute("cx", hx); dot.setAttribute("cy", Y(hit.y)); dot.setAttribute("visibility", "visible"); }
      tip.textContent = hit.text; tip.hidden = false;
      const left = hx + 14 + tip.offsetWidth > w ? hx - 14 - tip.offsetWidth : hx + 14;
      tip.style.left = `${Math.max(0, left * box.clientWidth / w)}px`;
      tip.style.top = `${Math.max(0, Math.min(py, h - tip.offsetHeight - 4))}px`;
      cfg.onText(hit.text);
    }
    function onDown(ev) {
      if (ev.button !== 0) return;
      const [px, py] = local(ev);
      if (!inside(px, py)) return;
      drag = [px, py];
      svg.setPointerCapture(ev.pointerId);
      hide();
    }
    function onUp(ev) {
      if (!drag) return;
      const [px, py] = local(ev), [ax, ay] = drag;
      drag = null;
      zoomBox.setAttribute("visibility", "hidden");
      if (Math.abs(px - ax) < 6 || Math.abs(py - ay) < 6) return;           // a click, not a box
      const xa = dataX(Math.min(ax, px)), xb = dataX(Math.max(ax, px)), ya = dataY(Math.max(ay, py)), yb = dataY(Math.min(ay, py));
      view = { x0: xa, x1: xb, y0: ya, y1: yb };
      render();
    }
    function onLeave() { if (!drag) { hide(); cfg.onText(null); } }
    function onWheel(ev) {
      if (!(ev.ctrlKey || ev.metaKey)) return;                              // a plain wheel scrolls the page
      ev.preventDefault();
      const [px, py] = local(ev);
      if (!inside(px, py)) return;
      view = zoomAbout(view, (px - M.l) / pw(), (py - M.t) / ph(), ev.deltaY < 0 ? 0.8 : 1.25);
      render();
    }
    function reset() { view = { ...initial }; render(); }
    if (typeof ResizeObserver !== "undefined") {
      let last = 0;
      new ResizeObserver(() => { if (box.clientWidth && Math.abs(box.clientWidth - last) > 1) { last = box.clientWidth; render(); } }).observe(box);
    }
    render();
    return { render, reset, box, view: () => ({ ...view }), setView(v) { view = { ...v }; render(); } };
  }

  Object.assign(shared, { COLORS, DASHES, svgEl, el, createFrame });

  function buildWaves(fig, data) {
    const body = fig.querySelector(".siplot-body"), bar = el("div", "siplot-bar"), read = el("p", "siplot-read");
    const hint = "Point at a curve for the time and voltage of its nearest sample. Drag a box to zoom, Ctrl or ⌘ + wheel to zoom about the pointer, double click to reset.";
    read.textContent = hint;
    const frames = [], curves = data.curves;
    curves.forEach((c) => { c.on = true; });
    const resetBtn = el("button", "", "Reset zoom");
    resetBtn.type = "button";
    resetBtn.addEventListener("click", () => frames.forEach((f) => f.reset()));
    bar.appendChild(resetBtn);
    curves.forEach((c, i) => {
      const b = el("button", "legend"), sw = el("span", "swatch");
      sw.style.borderTopColor = `var(--s${i % COLORS})`;
      const dash = DASHES[Math.floor(i / COLORS) % DASHES.length];
      if (dash) sw.style.borderTopStyle = dash === DASHES[1] ? "dashed" : "dotted";
      b.type = "button"; b.setAttribute("aria-pressed", "true");
      b.append(sw, document.createTextNode(c.label));
      b.title = `${c.samples} samples${c.shown < c.samples ? `, ${c.shown} shown` : ""}`;
      b.addEventListener("click", () => {
        c.on = !c.on; b.setAttribute("aria-pressed", String(c.on));
        frames.forEach((f) => f.render());
      });
      bar.appendChild(b);
    });
    body.append(bar);
    const tr = finiteRange(curves.map((c) => c.t));
    if (!tr) { body.append(el("p", "muted", "No sample to draw.")); return; }
    const [tMin, tMax] = tr;
    const { scale, unit } = timeUnit(Math.max(tMax - tMin, 1e-12));
    const [x0, x1] = tMax > tMin ? [tMin / scale, tMax / scale] : pad(tMin / scale, tMax / scale, 0.5);
    data.probes.forEach((p) => {
      if (p.title) body.append(el("div", "siplot-title", p.title));
      const yr = finiteRange([...curves.map((c) => c.v[p.pin] || []), p.thresholds.map((t) => t.v), p.levels.map((t) => t.v)]);
      if (!yr) { body.append(el("p", "muted", `${p.pin}: no finite sample to draw.`)); return; }
      const [y0, y1] = pad(yr[0], yr[1], 0.06);
      const frame = createFrame(body, {
        height: 250, label: `Waveform at ${p.pin}`, xLabel: `time (${unit})`, yLabel: `${p.pin} (V)`,
        bounds: { x0, x1, y0, y1 },
        xFmt: (v) => fmtNum(v, 4), yFmt: (v) => fmtNum(v, 4),
        draw(g, X, Y, view, area) {
          p.levels.forEach((l) => {
            svgEl("line", { class: "level", x1: area.l, x2: area.r, y1: Y(l.v), y2: Y(l.v) }, g);
            const all = (l.corners || []).length === (p.corners || []).length;
            svgEl("text", { class: "level", x: area.l + 4, y: Y(l.v) - 3 }, g).textContent =
              `${l.name} ${fmtNum(l.v)} V${all ? "" : " (" + l.corners.join(", ") + ")"}`;
          });
          p.thresholds.forEach((t) => {
            svgEl("line", { class: "th", x1: area.l, x2: area.r, y1: Y(t.v), y2: Y(t.v) }, g);
            const all = t.corners.length === (p.corners || []).length;
            svgEl("text", { class: "th", x: area.r - 4, y: Y(t.v) - 3, "text-anchor": "end" }, g).textContent =
              `${t.name} ${fmtNum(t.v)} V${all ? "" : " (" + t.corners.join(", ") + ")"}`;
          });
          curves.forEach((c, i) => {
            const v = c.v[p.pin];
            if (!c.on || !v) return;
            let d = "", pen = false;
            for (let k = 0; k < c.t.length; k++) {
              if (v[k] === null || c.t[k] === null) { pen = false; continue; }
              d += `${pen ? "L" : "M"}${X(c.t[k] / scale).toFixed(2)},${Y(v[k]).toFixed(2)}`;
              pen = true;
            }
            const path = svgEl("path", { class: "curve", d, stroke: `var(--s${i % COLORS})` }, g);
            const dash = DASHES[Math.floor(i / COLORS) % DASHES.length];
            if (dash) path.setAttribute("stroke-dasharray", dash);
          });
        },
        hit(xd, yd, view, sx, sy) {
          const n = nearestSample(curves, p.pin, xd * scale, yd, sx / scale, sy);
          if (!n) return null;
          const t = n.curve.t[n.index], v = n.curve.v[p.pin][n.index];
          return { x: t / scale, y: v, text: `${n.curve.label}, ${p.pin}${p.role ? " (" + p.role + ")" : ""}: t = ${fmtNum(t / scale, 6)} ${unit}, V = ${fmtNum(v, 5)} V` };
        },
        onText: (t) => { read.textContent = t || hint; },
      });
      frames.push(frame);
    });
    body.append(read);
  }

  const MARK = { pad: "s3", via: "s7", via_stub: "s1", branch: "s2", copper: "s5", slot: "s3", notch: "s4",
    plane_split: "s6", reference_change: "s5", series_part: "s0" };

  function buildZ0(fig, data) {
    const body = fig.querySelector(".siplot-body"), bar = el("div", "siplot-bar"), read = el("p", "siplot-read");
    const q = data.quantity || "Z0";
    const hint = `Point at the profile for the position, ${q} with its ${data.quantity ? "error" : "estimate"} and the section. Drag a box to zoom, Ctrl or ⌘ + wheel to zoom about the pointer, double click to reset.`;
    read.textContent = hint;
    const frames = [], resetBtn = el("button", "", "Reset zoom");
    resetBtn.type = "button";
    resetBtn.addEventListener("click", () => frames.forEach((f) => f.reset()));
    bar.appendChild(resetBtn);
    body.append(bar);
    const limits = data.limits || [], hasLimits = limits.length > 0;
    data.routes.forEach((r) => {
      const zr = finiteRange([limits.map((l) => l.v), ...r.sections.map((s) => [s.z_ohm, s.z_low_ohm, s.z_high_ohm])]);
      const [y0, y1] = zr ? pad(zr[0], zr[1], 0.2) : [0, 100];
      const marks = (x) => r.markers.filter((m) => x >= m.start_mm && x <= m.end_mm);
      body.append(el("div", "siplot-title", r.name));
      const frame = createFrame(body, {
        height: 220, label: `${q} profile of ${r.name}`, xLabel: data.xlabel || "distance from the driver (mm of track)", yLabel: `${q} (Ω)`,
        bounds: { x0: 0, x1: r.length_mm || 1, y0, y1 }, xFmt: (v) => fmtNum(v, 5), yFmt: (v) => fmtNum(v, 4),
        draw(g, X, Y, view, area) {
          r.markers.forEach((m) => {
            const color = `var(--${MARK[m.kind] || "s4"})`;
            if (m.end_mm > m.start_mm) svgEl("rect", { class: "mark", x: X(m.start_mm), y: area.t, width: Math.max(1, X(m.end_mm) - X(m.start_mm)), height: area.b - area.t, fill: color }, g);
            else svgEl("line", { class: "markline", x1: X(m.start_mm), x2: X(m.start_mm), y1: area.t, y2: area.b, stroke: color }, g);
          });
          r.sections.forEach((s) => {
            if (s.z_ohm === null || s.z_ohm === undefined) {
              svgEl("rect", { class: data.quantity ? "nodata" : "gap", x: X(s.start_mm), y: area.t, width: Math.max(1, X(s.end_mm) - X(s.start_mm)), height: area.b - area.t }, g);
              return;
            }
            if (s.z_low_ohm !== null && s.z_low_ohm !== undefined) {
              svgEl("rect", { class: "band", x: X(s.start_mm), y: Y(s.z_high_ohm), width: Math.max(1, X(s.end_mm) - X(s.start_mm)), height: Math.max(1, Y(s.z_low_ohm) - Y(s.z_high_ohm)) }, g);
            }
            const line = svgEl("line", { class: `step${hasLimits ? " " + s.verdict : ""}`, x1: X(s.start_mm), x2: X(s.end_mm), y1: Y(s.z_ohm), y2: Y(s.z_ohm) }, g);
            if (s.dashed !== undefined ? s.dashed : s.accuracy !== "within") line.setAttribute("stroke-dasharray", "6 3");
          });
          limits.forEach((l) => {
            svgEl("line", { class: "th", x1: area.l, x2: area.r, y1: Y(l.v), y2: Y(l.v) }, g);
            svgEl("text", { class: "th", x: area.l + 4, y: Y(l.v) - 3 }, g).textContent = `${l.name} ${fmtNum(l.v)}`;
          });
        },
        hit(xd) {
          const s = sectionAt(r.sections, xd), m = marks(xd);
          const over = m.length ? `; over ${m.map((k) => `${k.kind.replace(/_/g, " ")} ${k.items.join(" ")}`.trim()).join(", ")}` : "";
          if (!s) return m.length ? { x: xd, y: null, text: `${fmtNum(xd, 5)} mm${over.replace(/^;/, ":")}` } : null;
          return { x: xd, y: s.z_ohm, text: `${fmtNum(xd, 5)} mm: ${z0Text(s, q)}${over}` };
        },
        onText: (t) => { read.textContent = t || hint; },
      });
      frames.push(frame);
    });
    body.append(read);
  }

  function start() {               // each figure on its own: one that cannot be drawn says so, the others draw
    eachGuarded(document.querySelectorAll("figure.siplot"), (fig) => {
      const script = fig.querySelector("script.si-plot-data");
      if (!script || fig.dataset.drawn) return;
      fig.dataset.drawn = "1";
      const data = JSON.parse(script.textContent);
      if (fig.dataset.kind === "waves") buildWaves(fig, data); else buildZ0(fig, data);
    }, (fig, e) => {
      const body = fig.querySelector(".siplot-body") || fig;
      body.replaceChildren(el("p", "fail", `This plot could not be drawn: ${e && e.message ? e.message : e}`));
    });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
