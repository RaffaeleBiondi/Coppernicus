(() => {
"use strict";
const M = JSON.parse(document.getElementById("meta").textContent);
const $ = (id) => document.getElementById(id);
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v);
  }
  for (const k of kids) if (k !== null && k !== undefined) e.append(k instanceof Node ? k : String(k));
  return e;
}
// pure (no DOM: tests/test_report_hover.py runs this block in node) ------------------------
const ok = (x) => typeof x === "number" && isFinite(x);
function sig(x, n = 4) { if (!ok(x)) return "–"; if (x === 0) return "0";
  const a = Math.abs(x); return (a >= 1e-3 && a < 1e6) ? String(Number(x.toPrecision(n))) : x.toExponential(n - 1); }
// mV, % and V the CLI prints as 0 at its decimals (2, 2, 5) read 0 here too, not as 5.971e-10.
const mv = (x, n = 4) => (ok(x) && Math.abs(x) < 0.005 ? "0.00" : sig(x, n));
const pct = (x, n = 3) => (ok(x) && Math.abs(x) < 0.005 ? "0.00" : sig(x, n));
const volt = (x, n = 6) => (ok(x) && Math.abs(x) < 5e-6 ? "0.00000" : sig(x, n));
function fix(x, d) { return ok(x) ? x.toFixed(d) : "–"; }
function xy(x, y) { return `(${fix(x, 2)}, ${fix(y, 2)}) mm`; }
// The label beside the pointer, as the app's: {lead, secondary, lines}, what app/hover.py's
// hover_readout gives with the map's value and the layer (lead, secondary, label_lines). lead:
// the value of the map shown at the app's precision ("7.261 mV", "3.29274 V", "2.65 A/mm²");
// secondary: the drop's % of the source voltage ("0.22 %"); lines, small and muted: the drop's
// side ("drop below 3.3 V") and the layer. The readout line under the map keeps its finer digits.
// at: {V, J} under the pointer (V NaN: copper with no path to a source, "not connected" as in
// the app); null off copper: no label.
function hoverLabel(field, at, rail, layer) {
  if (!at) return null;
  if (!ok(at.V)) return { lead: "", secondary: "", lines: ["not connected", layer] };
  if (field === "voltage") return { lead: `${at.V.toFixed(5)} V`, secondary: "", lines: [layer] };
  if (field === "current") return { lead: `${at.J.toFixed(2)} A/mm²`, secondary: "", lines: [layer] };
  // nom: the source voltage in the solve's frame (as vref; v_ref_v moves with an S2 reference,
  // at.V with it, so their difference, the drop, does not).
  const nom = rail.v_ref_v + (rail.v_offset_v || 0);
  const unit = rail.drop_unit || `mV below ${sig(nom, 4)} V`, cut = unit.indexOf(" ");
  const drop = (rail.drop_sign === -1 ? -1 : 1) * (rail.v_ref_v - at.V) * 1e3;      // as dropSign
  return { lead: `${drop.toFixed(3)} ${unit.slice(0, cut)}`,
    secondary: nom ? `${(drop / (10 * Math.abs(nom))).toFixed(2)} %` : "",
    lines: [`${rail.drop_word || "drop"} ${unit.slice(cut + 1)}`, layer] };
}
// Top-left corner of a label of size [w, h] beside the cursor, in a viewport [w, h] (px, y down):
// 16 px right and 12 px down, flipped to the left or above where it would leave the viewport,
// then clamped inside (app/hover.py label_position, to the pixel).
function labelPosition([cx, cy], [w, h], [vw, vh], [ox, oy] = [16, 12]) {
  const x = cx + ox + w <= vw ? cx + ox : cx - ox - w, y = cy + oy + h <= vh ? cy + oy : cy - oy - h;
  return [Math.trunc(Math.min(Math.max(x, 0), Math.max(vw - w, 0))),
          Math.trunc(Math.min(Math.max(y, 0), Math.max(vh - h, 0)))];
}
// end pure -----------------------------------------------------------------------------------

// ---------------------------------------------------------------- state
const S = { rail: 0, layer: 0, field: "drop", view: null, mark: null, drag: null,
  show: { sources: true, loads: true, hotspots: true } };
const FIELDS = [["drop", "Drop"], ["voltage", "Voltage"], ["current", "Current density"]];
const data = new Map(), images = new Map(), luts = new Map();
const canvas = $("map"), ctx = canvas.getContext("2d");
const R = () => M.rails[S.rail], L = () => R().layers[S.layer];

// ---------------------------------------------------------------- decoding
async function inflate(id) {
  const bin = atob(document.getElementById(id).textContent);
  const u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  const stream = new Blob([u8]).stream().pipeThrough(new DecompressionStream("deflate"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}
function undelta(raw, nx, ny) {   // high bytes, then low bytes, of row-wise differences
  const n = nx * ny, out = new Uint16Array(n);
  for (let r = 0; r < ny; r++) {
    let acc = 0; const o = r * nx;
    for (let i = 0; i < nx; i++) { acc = (acc + ((raw[o + i] << 8) | raw[n + o + i])) & 0xffff; out[o + i] = acc; }
  }
  return out;
}
function layerData(ri, li) {
  const key = ri + ":" + li;
  if (!data.has(key)) {
    const lay = M.rails[ri].layers[li], g = lay.grid;
    data.set(key, Promise.all([inflate(lay.v), inflate(lay.j)]).then(([v, j]) =>
      ({ v: undelta(v, g.nx, g.ny), j: undelta(j, g.nx, g.ny) })));
    if (data.size > 4) data.delete(data.keys().next().value);
  }
  return data.get(key);
}
function rgba(rgb) { return ((255 << 24) | ((rgb & 255) << 16) | (((rgb >> 8) & 255) << 8) | ((rgb >> 16) & 255)) >>> 0; }
function lutFor(ri, li, field) {
  const key = field === "current" ? `${ri}:${li}:c` : `${ri}:${field}`;
  if (luts.has(key)) return luts.get(key);
  const rail = M.rails[ri], lut = new Uint32Array(65536);
  const cm = (field === "current" ? M.cmaps.magma : M.cmaps.viridis).map(rgba);
  const pick = (t) => cm[Math.max(0, Math.min(255, Math.round(t * 255)))];
  if (field === "current") {
    const lay = rail.layers[li], step = lay.j_hi_a_mm2 / (M.codes.j - 1), top = lay.j_scale_a_mm2;
    for (let c = 1; c < 65536; c++) lut[c] = pick(Math.min(((c - 1) * step) / top, 1));
  } else {
    const span = rail.v_hi_v - rail.v_lo_v, step = span / (M.codes.v - 1);
    lut[1] = rgba(0xb4b4b4);
    for (let c = 2; c < 65536; c++) {
      const v = rail.v_lo_v + (c - 2) * step;
      lut[c] = pick(field === "drop" ? (rail.drop_max_mv > 0 ? (dropSign(rail) * (rail.v_ref_v - v) * 1e3) / rail.drop_max_mv : 0)
                                     : (span > 0 ? (v - rail.v_lo_v) / span : 0));
    }
  }
  luts.set(key, lut);
  return lut;
}
async function layerImage(ri, li, field) {
  const key = `${ri}:${li}:${field}`;
  if (images.has(key)) return images.get(key);
  const d = await layerData(ri, li), g = M.rails[ri].layers[li].grid;
  const codes = field === "current" ? d.j : d.v, lut = lutFor(ri, li, field);
  const cv = document.createElement("canvas"); cv.width = g.nx; cv.height = g.ny;
  const c2 = cv.getContext("2d"), img = c2.createImageData(g.nx, g.ny), px = new Uint32Array(img.data.buffer);
  for (let i = 0; i < codes.length; i++) px[i] = lut[codes[i]];
  c2.putImageData(img, 0, 0);
  images.set(key, cv);
  if (images.size > 4) images.delete(images.keys().next().value);
  return cv;
}

// ---------------------------------------------------------------- view
function bounds() {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const ring of M.outline) for (const [x, y] of ring) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  if (!isFinite(x0)) for (const lay of R().layers) { const g = lay.grid, c = R().cell_mm;
    x0 = Math.min(x0, g.x0); y0 = Math.min(y0, g.y0); x1 = Math.max(x1, g.x0 + g.nx * c); y1 = Math.max(y1, g.y0 + g.ny * c); }
  return [x0, y0, x1, y1];
}
function size() {
  const r = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.round(r.width * dpr)); canvas.height = Math.max(1, Math.round(r.height * dpr));
  return [r.width, r.height, dpr];
}
function fit() {
  const [w, h] = size(), [x0, y0, x1, y1] = bounds();
  const s = 0.94 * Math.min(w / Math.max(x1 - x0, 1e-6), h / Math.max(y1 - y0, 1e-6));
  S.view = { s, tx: (w - (x1 - x0) * s) / 2 - x0 * s, ty: (h - (y1 - y0) * s) / 2 - y0 * s };
  draw();
}
function zoomTo(x, y, mm) {
  const [w, h] = size(), s = Math.min(w, h) / mm;
  S.view = { s, tx: w / 2 - x * s, ty: h / 2 - y * s }; draw();
}
let drawSeq = 0;
async function draw() {
  const seq = ++drawSeq, [w, h, dpr] = size(), v = S.view;
  if (!v) return;
  const busy = $("busy"), key = `${S.rail}:${S.layer}:${S.field}`;
  if (!images.has(key)) busy.hidden = false;
  let img = null;
  try { img = await layerImage(S.rail, S.layer, S.field); }
  catch (e) { busy.textContent = "Could not decode this layer: " + e; busy.hidden = false; return; }
  if (seq !== drawSeq) return;
  busy.hidden = true;
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, canvas.width, canvas.height);
  const g = L().grid, c = R().cell_mm;
  ctx.setTransform(dpr * v.s, 0, 0, dpr * v.s, dpr * v.tx, dpr * v.ty);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(img, g.x0, g.y0, g.nx * c, g.ny * c);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const X = (x) => x * v.s + v.tx, Y = (y) => y * v.s + v.ty;
  ctx.lineWidth = 1.2; ctx.strokeStyle = getComputedStyle(document.body).color; ctx.globalAlpha = 0.55;
  for (const ring of M.outline) { ctx.beginPath(); ring.forEach(([x, y], i) => i ? ctx.lineTo(X(x), Y(y)) : ctx.moveTo(X(x), Y(y))); ctx.closePath(); ctx.stroke(); }
  ctx.globalAlpha = 1; ctx.font = "600 12px system-ui, sans-serif"; ctx.lineJoin = "round";
  const label = (text, x, y, color) => {          // a light halo keeps labels legible on any colour
    ctx.lineWidth = 3.5; ctx.strokeStyle = "rgba(255,255,255,0.9)"; ctx.strokeText(text, X(x) + 7, Y(y) - 6);
    ctx.fillStyle = color; ctx.fillText(text, X(x) + 7, Y(y) - 6); ctx.lineWidth = 1.2; };
  if (S.show.sources) for (const t of R().sources) { ctx.fillStyle = "#1a9850"; ctx.strokeStyle = "#fff";
    for (const [x, y] of t.pads) { ctx.beginPath(); ctx.moveTo(X(x), Y(y) - 7); ctx.lineTo(X(x) + 6, Y(y) + 5); ctx.lineTo(X(x) - 6, Y(y) + 5); ctx.closePath(); ctx.fill(); ctx.stroke(); }
    if (t.pads.length) label(t.name, t.pads[0][0], t.pads[0][1], "#1a9850"); }
  if (S.show.loads) for (const t of R().loads) { ctx.fillStyle = "#d73027"; ctx.strokeStyle = "#fff";
    for (const [x, y] of t.pads) { ctx.beginPath(); ctx.arc(X(x), Y(y), 5, 0, 2 * Math.PI); ctx.fill(); ctx.stroke(); }
    if (t.pads.length) label(t.name, t.pads[0][0], t.pads[0][1], "#d73027"); }
  if (S.show.hotspots) for (const p of R().problems) if (p.kind === "hotspot" && p.layer === L().name) {
    ctx.strokeStyle = p.severity === "fail" ? "#ff1744" : p.severity === "attention" ? "#ffc400" : "#ff9800"; ctx.lineWidth = 2.5;
    const x = X(p.x_mm), y = Y(p.y_mm);
    ctx.beginPath(); ctx.moveTo(x - 6, y - 6); ctx.lineTo(x + 6, y + 6); ctx.moveTo(x + 6, y - 6); ctx.lineTo(x - 6, y + 6); ctx.stroke(); }
  if (S.mark) { ctx.strokeStyle = "#2f6fb2"; ctx.lineWidth = 2.5; ctx.beginPath();
    ctx.arc(X(S.mark[0]), Y(S.mark[1]), 14, 0, 2 * Math.PI); ctx.stroke(); }
  if (S.hover && !S.drag) hover(S.hover);        // the board, layer, field or rail changed under it
}

// ---------------------------------------------------------------- readout
// The label beside the pointer (hoverLabel), inside the map's box; S.hover: the pointer's last
// place on the map (null once it left), read again when the map changes under it (draw).
const hoverBox = el("div", { class: "hoverlabel", "aria-hidden": "true" });
hoverBox.hidden = true;
canvas.parentElement.append(hoverBox);
let hoverSeq = 0;                       // the latest pointer event; an older one's late decode is dropped
function hideHover() { hoverBox.hidden = true; }
function showHover(ev, parts) {
  if (!parts) { hideHover(); return; }
  hoverBox.textContent = "";
  if (parts.lead) hoverBox.append(el("div", {}, el("span", { class: "lead" }, parts.lead),
    parts.secondary ? el("span", { class: "sec" }, parts.secondary) : null));
  for (const line of parts.lines) hoverBox.append(el("div", { class: "rest" }, line));
  hoverBox.hidden = false;
  const r = canvas.getBoundingClientRect();
  const [x, y] = labelPosition([ev.clientX - r.left, ev.clientY - r.top], [hoverBox.offsetWidth, hoverBox.offsetHeight],
    [r.width, r.height]);
  hoverBox.style.left = `${x}px`; hoverBox.style.top = `${y}px`;
}
// The pointer at ev: the readout line under the map, then the label of the same point; a later
// event, or the pointer leaving the map, drops this one's label (its layer may be decoding).
async function hover(ev) {
  const seq = ++hoverSeq, p = await readout(ev);
  if (seq === hoverSeq) showHover(ev, p ? hoverLabel(S.field, p, p.rail, p.layer) : null);
}
async function readout(ev) {
  if (!S.view) return;
  const r = canvas.getBoundingClientRect(), x = (ev.clientX - r.left - S.view.tx) / S.view.s,
        y = (ev.clientY - r.top - S.view.ty) / S.view.s;
  const rail = R(), lay = L(), g = lay.grid, c = rail.cell_mm;
  const i = Math.floor((x - g.x0) / c), j = Math.floor((y - g.y0) / c);
  const out = $("readout");
  const where = `${xy(x, y)} on ${lay.name}`;
  if (i < 0 || j < 0 || i >= g.nx || j >= g.ny) { out.textContent = `${where}: no copper of ${rail.label} here.`; return; }
  const d = await layerData(S.rail, S.layer), k = j * g.nx + i, cv = d.v[k], cj = d.j[k];
  if (cv === 0) { out.textContent = `${where}: no copper of ${rail.label} here.`; return; }
  const vstep = (rail.v_hi_v - rail.v_lo_v) / (M.codes.v - 1), jstep = lay.j_hi_a_mm2 / (M.codes.j - 1);
  const J = (cj - 1) * jstep;
  let text;
  if (cv === 1) text = `${where}: copper with no path to a source (no voltage); |J| = 0.`;
  else { const V = rail.v_lo_v + (cv - 2) * vstep, drop = dropSign(rail) * (rail.v_ref_v - V) * 1e3, nom = vref(rail);
    text = `${where}: V = ${volt(V, 7)} V${rail.reference ? ` from 0 V at ${rail.reference}` : ""} · ${rail.drop_word || "drop"} = ${mv(drop)} mV (${nom ? sig(100 * drop / 1e3 / Math.abs(nom), 3) : "n/a"} %) · |J| = ${sig(J, 4)} A/mm²`; }
  out.textContent = "";
  out.append(text, el("br"), el("span", { class: "muted small" },
    `Values at the centre of the ${sig(c, 3)} mm cell under the pointer, (${fix(g.x0 + (i + 0.5) * c, 3)}, ${fix(g.y0 + (j + 0.5) * c, 3)}) mm, ` +
    `taken from the full-resolution solution; stored in steps of ${sig(vstep * 1e6, 2)} µV and ${sig(jstep, 2)} A/mm².`));
  return { V: cv === 1 ? NaN : rail.v_lo_v + (cv - 2) * vstep, J, rail, layer: lay.name };   // for hover
}

// ---------------------------------------------------------------- colour bar and notes
// drop = drop_sign · (v_ref − V), as the app shows it: +1 on a positive rail, −1 on a negative
// one (toward 0 V) and on a ground above 0 V (a rise), +1 on a ground below 0 V (a shift: its
// depth below 0 V); reports written before the field have +1. drop_word: drop, rise or shift.
function dropSign(rail) { return rail.drop_sign === -1 ? -1 : 1; }
// A power tree shown from another 0 V (reference, v_offset_v; S2): v_lo_v, v_hi_v and v_ref_v are
// in that frame, so the voltage map and its readout are; the drop (v_ref_v − V) is not moved, and
// the % and the words are decided on the solve's own v_ref, given back here.
function vref(rail) { return rail.v_ref_v + (rail.v_offset_v || 0); }
function dropTitle(rail) { return { rise: "ground rise", shift: "ground shift" }[rail.drop_word] || "drop"; }

function bar() {
  const rail = R(), lay = L(), cb = $("bar"), c2 = cb.getContext("2d");
  const cm = S.field === "current" ? M.cmaps.magma : M.cmaps.viridis;
  for (let i = 0; i < 256; i++) { const rgb = cm[255 - i]; c2.fillStyle = `rgb(${rgb >> 16},${(rgb >> 8) & 255},${rgb & 255})`; c2.fillRect(0, i, 18, 1); }
  let top, bottom, unit, note;
  if (S.field === "drop") { top = sig(rail.drop_max_mv, 4); bottom = "0"; unit = rail.drop_unit || `mV below ${sig(vref(rail), 4)} V`;
    note = (rail.drop_word === "shift" ? "Shift below 0 V (a ground under a negative rail)."
      : dropSign(rail) < 0 ? (vref(rail) ? "Drop toward 0 V from the source voltage (a negative rail)." : "Rise above 0 V (a ground).")
      : "Drop below the source voltage.") + " Same scale on every layer of the rail."; }
  else if (S.field === "voltage") { top = sig(rail.v_hi_v, 7); bottom = sig(rail.v_lo_v, 7); unit = "V";
    note = (rail.reference ? `From 0 V at ${rail.reference}: the solve's 0 V reads ${sig(-rail.v_offset_v * 1e3, 4)} mV here; ` +
      "the drop map and every verdict stay from the solve's 0 V. " : "") + "Same scale on every layer of the rail."; }
  else { top = "≥ " + sig(lay.j_scale_a_mm2, 4); bottom = "0"; unit = "A/mm²";
    note = "Scale clipped at this layer's 99.5th percentile of |J|. " +
      `The point maximum on this layer, ${sig(lay.j_point_max_a_mm2, 4)} A/mm², sits at a sharp corner or a hole edge and is mesh-dependent: use the hotspot means.`; }
  $("bar-top").textContent = top; $("bar-bottom").textContent = bottom; $("bar-unit").textContent = unit;
  // Above the |J| scale: the layer's peak (mesh-dependent) and its verdict as the problem list
  // judged it (j_check, written by Python; reports written before it have none).
  const chk = $("bar-check"), jc = S.field === "current" ? lay.j_check : null;
  chk.textContent = ""; chk.hidden = !jc;
  if (jc) {
    chk.append(el("div", {}, el("strong", {}, jc.peak_text), " ",
      el("span", { class: "muted small", title: jc.peak_tip }, `(${jc.peak_note})`)));
    if (jc.verdict_text) chk.append(el("div", { class: "v-" + jc.verdict }, jc.verdict_text));
  }
  $("scalenote").textContent = note + " Grey: copper with no path to a source.";
}

// ---------------------------------------------------------------- panels
function card(k, v, d) { return el("div", { class: "card" }, el("div", { class: "k" }, k), el("div", { class: "v" }, v), d ? el("div", { class: "d" }, d) : null); }
function badge(verdict) {
  if (verdict === "fail") return el("span", { class: "badge fail" }, "FAIL");
  if (verdict === "pass") return el("span", { class: "badge pass" }, "PASS");
  return el("span", { class: "badge nj" }, "not judged");
}
// A problem's badge: FAIL (over a limit you set), ATTENTION (above Coppernicus's
// current-density default: never a verdict) or none (ranked).
function severityBadge(p) {
  if (p.severity === "fail") return el("span", { class: "badge fail" }, "FAIL");
  if (p.severity === "attention") return el("span", { class: "badge attention", title: "Above Coppernicus's current-density default: not a verdict" }, "ATTENTION");
  return "";
}
function table(id, head, rows, onclick) {
  const t = $(id); t.textContent = "";
  t.append(el("thead", {}, el("tr", {}, ...head.map(([h, cls]) => el("th", cls ? { class: cls } : {}, h)))));
  const body = el("tbody");
  rows.forEach((cells, n) => { const tr = el("tr", {}, ...cells.map(([v, cls]) => el("td", cls ? { class: cls } : {}, v)));
    if (onclick) tr.addEventListener("click", () => { for (const o of body.children) o.classList.remove("sel"); tr.classList.add("sel"); onclick(n); });
    body.append(tr); });
  t.append(body);
}
function panels() {
  const rail = R(), w = rail.worst;
  const v = $("verdict"); v.textContent = ""; v.className = rail.verdict;
  v.append(el("strong", {}, rail.label), " ", badge(rail.verdict), " ", el("span", {}, rail.verdict_text));
  if (rail.nets.length > 1) v.append(el("div", { class: "muted small" },
    (rail.tree ? "Solved together (joined by net ties or links): " : "Solved together through net ties: ") + rail.nets.join(", ")));
  const cards = $("worst"); cards.textContent = "";
  if (w.load) cards.append(card("Worst load", `${w.load.name}: ${mv(w.load.drop_mv)} mV`, rail.tree
    ? `${pct(w.load.drop_pct)} % from ${sig(w.load.nominal_v, 4)} V nominal, across its supply and ground pins`
    : `${pct(w.load.drop_pct)} % ${dropSign(rail) < 0 ? "above" : "below"} ${sig(rail.v_ref_v, 4)} V`));
  cards.append(card(`Largest ${dropTitle(rail)} on the copper`, `${mv(w.max_drop_mv)} mV`,
    vref(rail) ? `${pct(w.max_drop_pct)} %` : rail.drop_unit));
  cards.append(card("Copper loss", `${sig(w.power_loss_w * 1e3, 4)} mW`, w.busiest_layer ? `most on ${w.busiest_layer}` : null));
  if (w.hotspot) cards.append(card("Strongest current crowding", `${sig(w.hotspot.mean_j_a_mm2, 4)} A/mm² mean`,
    `${w.hotspot.layer} at ${xy(w.hotspot.x_mm, w.hotspot.y_mm)}, over ${sig(w.hotspot.area_mm2, 3)} mm²${w.hotspot.elements ? ` (${w.hotspot.elements} mesh elements)` : ""}; peak ${sig(w.hotspot.peak_j_a_mm2, 4)} A/mm² is mesh-dependent at sharp corners`));
  if (w.via) cards.append(card("Most loaded via", `${sig(w.via.current_a, 4)} A`, `at ${xy(w.via.x_mm, w.via.y_mm)}, drill ${sig(w.via.drill_mm, 3)} mm`));
  table("problems", [["", ""], ["Kind", ""], ["Problem", ""], ["Layer", ""], ["Where", ""]],
    rail.problems.map((p) => [[severityBadge(p), ""], [p.kind_label || p.kind, ""],
      [el("span", {}, p.title, el("br"), el("span", { class: "muted small" }, p.detail)), ""], [p.layer || "–", ""], [xy(p.x_mm, p.y_mm), ""]]),
    (n) => { const p = rail.problems[n];
      if (p.layer) { const li = rail.layers.findIndex((l) => l.name === p.layer); if (li >= 0) setLayer(li, false); }
      if (!ok(p.x_mm) || !ok(p.y_mm)) { S.mark = null; draw(); return; }      // no place to zoom to
      S.mark = [p.x_mm, p.y_mm]; zoomTo(p.x_mm, p.y_mm, 8); $("map").scrollIntoView({ block: "nearest", behavior: "smooth" }); });
  const lim = rail.limits.max_drop_pct;
  // A tree group: the voltage across supply (input) and ground pins and the tree's verdict per
  // load, each by its own net's limit; a rail alone: the worst pin against the rail's limit.
  const verdictCell = (t) => t.status ? t.status : t.exceeds === null || t.exceeds === undefined
    ? (rail.tree || lim ? "not judged" : "no limit set") : (t.exceeds ? el("span", { class: "badge fail" }, "FAIL") : "within");
  // A tree group shows the mean across and the worst pins (which set the drop) side by side.
  const volts = (v) => [ok(v) ? volt(v, 7) : "–", "num"];
  $("loads-note").hidden = !rail.tree;
  table("loads", [["Load", ""], ["Ref", ""], ["Pins", "num"], ["Current (A)", "num"],
    ...(rail.tree ? [["Across, mean (V)", "num"], ["Worst pins (V)", "num"]] : [["V at worst pin (V)", "num"]]),
    ["Drop (mV)", "num"], ["Drop (%)", "num"],
    [rail.tree ? "Verdict" : lim ? `vs ${sig(lim, 3)} % limit` : "Limit", ""], ...(rail.tree ? [["Split", ""]] : [])],
    rail.loads.map((t) => [[t.estimated ? el("span", { title: "estimated at nominal voltages, without copper losses" }, t.name, " ", el("span", { class: "muted small" }, "estimated draw")) : t.name, ""], [t.ref, ""], [t.pins, "num"], [sig(t.current_a, 4), "num"],
      ...(rail.tree ? [volts(t.v_across_v), volts(t.v_worst_v)] : [volts(t.v_worst_v ?? t.v_min_v)]),
      [ok(t.drop_mv) ? mv(t.drop_mv) : "–", "num"], [ok(t.drop_pct) ? pct(t.drop_pct) : "–", "num"], [verdictCell(t), ""],
      ...(rail.tree ? [[splitCell(t), ""]] : [])]));
  netSplit(rail);
  table("sources", [["Source", ""], ["Ref", ""], ["Pins", "num"], ["Voltage (V)", "num"], ["Current (A)", "num"]],
    rail.sources.map((t) => [[t.name, ""], [t.ref, ""], [t.pins, "num"], [volt(t.v_v), "num"], [sig(t.current_a, 4), "num"]]));
  const losses = $("losses"); losses.textContent = "";
  const entries = Object.entries(rail.loss_breakdown_w).sort((a, b) => b[1] - a[1]), total = entries.reduce((s, e) => s + e[1], 0) || 1;
  for (const [k, val] of entries) losses.append(el("div", { class: "lossrow" }, el("span", {}, k),
    el("div", { class: "lossbar", style: `width:${Math.max(1, 100 * val / total)}%` }), el("span", { class: "num" }, `${sig(val * 1e3, 3)} mW`)));
  const set = $("settings"); set.textContent = "";
  for (const [k, val] of Object.entries(M.settings)) set.append(el("li", {}, `${k}: ${val === null ? "engine default" : val}`));
  set.append(el("li", {}, `map cells: ${sig(rail.cell_mm, 3)} mm`));
  if (rail.stats.triangles) set.append(el("li", {}, `mesh: ${rail.stats.triangles.toLocaleString("en-US")} triangles`));
  const fill = (id, items, empty) => { const ul = $(id); ul.textContent = ""; for (const s of items.length ? items : [empty]) ul.append(el("li", {}, s)); };
  fill("assumptions", [...rail.assumptions, ...rail.notes], "None.");
  fill("warnings", rail.warnings, "None.");
}
// A tree group's load or regulator input: its drop part by part (regulation, each net's copper,
// each link, the ground), which add up to the drop; shown, never judged. Expandable.
function splitCell(t) {
  const segs = t.segments || [];
  if (!segs.length) return "–";
  return el("details", { class: "split" }, el("summary", {}, `${segs.length} parts`),
    el("table", { class: "small" }, el("tbody", {}, ...segs.map((s) => el("tr", {},
      el("td", {}, s.what), el("td", {}, s.name), el("td", { class: "muted" }, `${s.from} → ${s.to}`),
      el("td", { class: "num" }, `${fix(s.mv, 3)} mV`))),
      el("tr", {}, el("td", {}, "total"), el("td", {}, ""), el("td", {}, ""),
        el("td", { class: "num" }, `${fix(t.segments_sum_mv, 3)} mV`)))));
}
// A tree group's nets (#netsplit, made once, after the loads): each one's range, where it is fed
// from, its drop (a ground: its rise) from there and its losses; a row zooms to its worst point.
function netSplit(rail) {
  let sec = $("netsplit");
  if (!sec) {
    sec = el("section", { id: "netsplit", "aria-label": "Nets of the group" }, el("h2", {}, "Nets"),
      el("p", { id: "netsplit-note", class: "muted small" }), el("div", { class: "tablewrap" }, el("table", { id: "netsplit-table" })));
    $("loads").closest("section").after(sec);
  }
  const rows = rail.tree ? rail.net_split || [] : [];
  sec.hidden = !rows.length;
  if (!rows.length) return;
  const rise = rows.some((n) => n.rise_mv !== undefined);
  $("netsplit-note").textContent = "Each net from where it is fed: its source's pins, or the side of the link it is reached " +
    `through (on a ground: the pins holding it at 0 V, or the link toward them). Shown, never judged.${rail.split_note ? " " + rail.split_note : ""}`;
  const worst = (n) => (rise ? n.at_max : n.at_min);
  table("netsplit-table", [["Net", ""], ["V min (V)", "num"], ["V max (V)", "num"], ["Fed from", ""],
    [rise ? "Rise from there (mV)" : "Drop from there (mV)", "num"], [rise ? "Highest at" : "Lowest at", ""],
    ["Copper (mW)", "num"], ["Vias (mW)", "num"]],
    rows.map((n) => [[n.net, ""], [ok(n.v_min_v) ? volt(n.v_min_v, 7) : "–", "num"], [ok(n.v_max_v) ? volt(n.v_max_v, 7) : "–", "num"],
      [n.entry ? `${n.entry.name} (${n.entry.pads.join(", ")})` : "–", ""],
      [fix(rise ? n.rise_mv : n.drop_mv, 3), "num"], [worst(n).layer ? `${xy(worst(n).x_mm, worst(n).y_mm)} on ${worst(n).layer}` : "–", ""],
      [sig(n.copper_loss_w * 1e3, 3), "num"], [sig(n.via_loss_w * 1e3, 3), "num"]]),
    (i) => { const p = worst(rows[i]);
      if (!p.layer) return;
      const li = rail.layers.findIndex((l) => l.name === p.layer); if (li >= 0) setLayer(li, false);
      S.mark = [p.x_mm, p.y_mm]; zoomTo(p.x_mm, p.y_mm, 8); $("map").scrollIntoView({ block: "nearest", behavior: "smooth" }); });
}
function buttons() {
  const lays = $("layers"); lays.textContent = "";
  R().layers.forEach((lay, i) => lays.append(el("button", { type: "button", "aria-pressed": String(i === S.layer),
    title: `${sig(lay.power_w * 1e3, 3)} mW lost on this layer`, onclick: () => setLayer(i, true) }, lay.name)));
  const fs = $("fields"); fs.textContent = "";
  for (const [f, name] of FIELDS) fs.append(el("button", { type: "button", "aria-pressed": String(f === S.field),
    onclick: () => { S.field = f; buttons(); bar(); draw(); } }, name));
}
function setLayer(i, redraw) { S.layer = i; buttons(); bar(); if (redraw) draw(); }
function setRail(ri) {
  S.rail = ri; S.mark = null;
  const busiest = R().layers.findIndex((l) => l.name === R().busiest);
  S.layer = Math.max(0, busiest);
  for (const [n, b] of [...$("rails").children].entries()) b.setAttribute("aria-selected", String(n === ri));
  buttons(); bar(); panels(); fit();
}

// ---------------------------------------------------------------- start
$("title").textContent = M.title;
$("subtitle").textContent = [M.project && `Project ${M.project}`, M.board && `board ${M.board}`,
  `${M.rails.length} rail${M.rails.length === 1 ? "" : "s"}`].filter(Boolean).join(" · ");
$("footer").textContent = `Generated by Coppernicus ${M.version} on ${M.generated}. Board files were only read. ` +
  "This page works offline: everything it shows is inside this file. Coordinates are mm in KiCad's frame (y down).";
M.rails.forEach((rail, ri) => $("rails").append(el("button", { type: "button", role: "tab", "aria-selected": "false",
  onclick: () => setRail(ri) }, rail.label, badge(rail.verdict))));
for (const k of ["sources", "loads", "hotspots"]) $("t-" + k).addEventListener("change", (e) => { S.show[k] = e.target.checked; draw(); });
$("fit").addEventListener("click", () => { S.mark = null; fit(); });
canvas.addEventListener("wheel", (e) => { e.preventDefault(); const r = canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
  const f = Math.exp(-e.deltaY * 0.0015), v = S.view; v.tx = mx - (mx - v.tx) * f; v.ty = my - (my - v.ty) * f; v.s *= f; draw(); }, { passive: false });
canvas.addEventListener("pointerdown", (e) => { S.drag = [e.clientX, e.clientY, S.view.tx, S.view.ty]; canvas.setPointerCapture(e.pointerId); hideHover(); });
canvas.addEventListener("pointermove", (e) => { S.hover = { clientX: e.clientX, clientY: e.clientY };
  if (S.drag) { S.view.tx = S.drag[2] + e.clientX - S.drag[0]; S.view.ty = S.drag[3] + e.clientY - S.drag[1]; draw(); } else hover(e); });
canvas.addEventListener("pointerup", (e) => { S.drag = null; hover(e); });
canvas.addEventListener("pointerleave", () => { S.hover = null; hoverSeq++; hideHover(); });
window.addEventListener("resize", () => draw());
document.addEventListener("coppernicus-theme", () => draw());   // the outline takes the text colour
if (typeof DecompressionStream === "undefined") { $("busy").textContent = "This browser cannot decompress the maps (no DecompressionStream); use a current Chrome, Edge, Firefox or Safari."; $("busy").hidden = false; }
if (M.tree) {                 // solve --tree --html: the tree's own tables, once for the page
  const T = M.tree, mw = (x) => (ok(x) ? sig(x * 1e3, 3) : "–");
  $("tree").hidden = false;
  $("tree-verdict").append(badge(T.verdict), " ", T.verdict_note || "");
  if ((T.warnings || []).length) {   // the tree's own warnings (the board's first), once for the page
    $("tree-warnings-box").hidden = false;
    for (const w of T.warnings) $("tree-warnings").append(el("li", {}, w));
  }
  // I max: a source's rated output current (PI_IMAX), beside I out; the tree judges it (verdict, problems).
  table("tree-vrms", [["VRM", ""], ["Kind", ""], ["Group", ""], ["V set (V)", "num"], ["V out (V)", "num"], ["I out (A)", "num"],
    ["I max (A)", "num"], ["V in (V)", "num"], ["I in (A)", "num"], ["Loss (mW)", "num"], ["", ""]],
    T.vrms.map((v) => [[v.name, ""], [v.kind, ""], [v.group, ""], [sig(v.v_set_v, 4), "num"], [volt(v.v_out_v), "num"],
      [sig(v.i_out_a, 4), "num"], [ok(v.i_max_a) ? sig(v.i_max_a, 4) : "–", "num"],
      [ok(v.v_in_v) ? volt(v.v_in_v) : "–", "num"], [ok(v.i_in_a) ? sig(v.i_in_a, 4) : "–", "num"],
      [mw(v.p_loss_w), "num"], [v.regulation || "", ""]]));
  table("tree-loads", [["Load", ""], ["Group", ""], ["I (A)", "num"], ["Nominal (V)", "num"], ["Across, mean (V)", "num"],
    ["Worst pins (V)", "num"], ["Drop (mV)", "num"], ["Drop (%)", "num"], ["Verdict", ""]],
    T.loads.map((l) => [[l.name, ""], [l.group, ""], [sig(l.current_a, 4), "num"], [sig(l.nominal_v, 4), "num"],
      [ok(l.v_across_v) ? volt(l.v_across_v) : "–", "num"], [ok(l.v_worst_v) ? volt(l.v_worst_v) : "–", "num"],
      [ok(l.drop_mv) ? mv(l.drop_mv) : "–", "num"],
      [ok(l.drop_pct) ? pct(l.drop_pct) : "–", "num"],
      [l.status || (l.exceeds_drop_limit ? el("span", { class: "badge fail" }, "FAIL") : l.exceeds_drop_limit === false ? "within" : "not judged"), ""]]));
  table("tree-links", [["Link", ""], ["Nets", ""], ["Current (A)", "num"], ["Loss (mW)", "num"]],
    (T.links || []).map((k) => [[k.name, ""], [(k.nets || []).join(" ↔ "), ""], [sig(k.current_a, 4), "num"], [mw(k.power_w), "num"]]));
  if (T.thermal) {            // Board temperature (solve --thermal): judged only against the user's limits
    const H = T.thermal, pad = (p) => (p ? `${p.ref}.${p.pad}${p.distance_mm ? ` (${sig(p.distance_mm, 2)} mm away)` : ""}` : "–");
    const c = (x) => (ok(x) ? sig(x, 4) : "–");
    $("thermal").hidden = false;
    $("thermal-verdict").append(badge(H.verdict), " ", H.verdict_note || "");
    // As temperature.py's pad_heat: the settings that heat pads of nets that are not solved.
    const padHeat = [Object.values(H.dissipation_w || {}).some((w) => w > 0) ? "dissipation_w" : "",
      H.regulator_heat === "part_pads" && (H.heat_by_kind_w || {})["VRM conversion"] > 0 ? "regulator_heat: part_pads" : ""]
      .filter(Boolean).join(" and ");
    const settled = H.settled === true ? "settled" : H.settled === false ? "not settled" : "one iteration: settling not checked";
    $("thermal-peak").textContent = `Grid peak ${c(H.peak_c)} °C (rise ${c(H.peak_rise_c)} °C) on ${H.peak_layer} at ` +
      `${xy(H.peak_x_mm, H.peak_y_mm)}, nearest pad ${pad(H.peak_nearest_pad)}: ` +
      `${padHeat ? `shown; over a limit it stops a pass (${padHeat})` : "shown, never judged"}. Ambient ` +
      `${c(H.ambient_c)} °C, airflow ${c(H.airflow_m_s)} m/s, ${H.iterations} iteration${H.iterations === 1 ? "" : "s"} (${settled}); ` +
      `heat ${c(H.heat_w)} W; grid ${H.grid_nx} × ${H.grid_ny} cells of ${c(H.grid_mm)} mm.` +
      (H.dissipation_w ? ` Part dissipation entered (in the heat): ${Object.entries(H.dissipation_w).sort((a, b) => b[1] - a[1])
        .map(([ref, w]) => `${ref} ${c(w)} W`).join(", ")}.` : "");
    table("thermal-layers", [["Layer", ""], ["Hottest copper (°C)", "num"], ["Rise (°C)", "num"], ["Where", ""], ["Nearest pad", ""],
      ["Group", ""], ["Verdict", ""]],
      (H.layers || []).map((r) => [[r.layer, ""], [c(r.t_max_c), "num"], [c(r.rise_c), "num"], [xy(r.x_mm, r.y_mm), ""],
        [pad(r.nearest_pad), ""], [r.group || "–", ""],
        [r.exceeds_limit ? el("span", { class: "badge fail" }, "FAIL") : r.exceeds_limit === false ? "within" : "not judged", ""]]));
    table("thermal-loads", [["Load", ""], ["Group", ""], ["At the ambient (mV)", "num"], ["Electro-thermal (mV)", "num"], ["Change (%)", "num"]],
      (H.loads || []).map((l) => [[l.name, ""], [l.group, ""], [c(l.drop_ambient_mv), "num"], [c(l.drop_mv), "num"], [c(l.change_pct), "num"]]));
    const maps = $("thermal-maps");
    for (const m of H.maps || []) maps.append(el("figure", {}, el("img", { src: m.png, alt: `Board temperature on ${m.layer}` }),
      el("figcaption", {}, `Board temperature on ${m.layer} (°C; every layer on one scale)`)));
    const ul = $("thermal-assumptions");
    for (const a of H.assumptions || []) ul.append(el("li", {}, a));
  }
}
// report.html#group=+3V3 opens that rail or group (by net or label); the first otherwise.
function railFromHash() {
  const m = /(?:^#|[#&])group=([^&]*)/.exec(location.hash || "");
  if (!m) return 0;
  let want = m[1];
  try { want = decodeURIComponent(want); } catch (e) { /* keep it as written */ }
  const i = M.rails.findIndex((r) => r.net === want || r.label === want);
  return i < 0 ? 0 : i;
}
if (M.rails.length) setRail(railFromHash());
window.addEventListener("hashchange", () => { const i = railFromHash(); if (M.rails.length && i !== S.rail) setRail(i); });
window.__coppernicus = { ready: () => layerImage(S.rail, S.layer, S.field).then(() => true), state: S };
})();
