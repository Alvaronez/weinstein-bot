/* BrAInstein · piezas comunes: cabecera, pie, formato y gráficos */
const REPO = "https://github.com/Alvaronez/weinstein-bot";
const DEMO = new URLSearchParams(location.search).has("demo");
const Q = DEMO ? "?demo" : "";

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const num = (x, d = 2) => x == null ? "—" : Number(x).toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (x, d = 2) => x == null ? "—" : (x > 0 ? "+" : x < 0 ? "−" : "") + num(Math.abs(x), d) + " %";
const sign = x => x == null || x === 0 ? "" : x > 0 ? "pos" : "neg";
const day = iso => new Date(String(iso).slice(0, 10) + "T12:00:00Z");
const fecha = iso => new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(day(iso));
const fechaCorta = iso => new Intl.DateTimeFormat("es-ES", { day: "numeric", month: "short", year: "2-digit", timeZone: "UTC" }).format(day(iso));
const FASES = { 1: "Fase 1", 2: "Fase 2", 3: "Fase 3", 4: "Fase 4" };
const fase = f => `<span class="phase f${f}">${FASES[f] || "—"}</span>`;

/* Lee un archivo de datos del bot; devuelve null si todavía no existe. */
const load = name => fetch((DEMO ? "demo/" : "") + name + "?" + Date.now())
  .then(r => r.ok ? r.json() : null).catch(() => null);

/* Datos del sistema publicado (siempre los reales). */
const get = name => fetch(name + "?" + Date.now()).then(r => r.ok ? r.json() : null).catch(() => null);

function table(el, cols, rows, empty) {
  el = typeof el === "string" ? $(el) : el;
  if (!rows || !rows.length) { el.innerHTML = `<div class="empty">${empty}</div>`; return; }
  el.innerHTML = "<table><thead><tr>" + cols.map(c => `<th class="${c.n ? "n" : ""}">${c.h}</th>`).join("") +
    "</tr></thead><tbody>" + rows.map(r => "<tr>" + cols.map(c =>
      `<td class="${c.n ? "n" : ""} ${c.cls ? c.cls(r) : ""}">${c.f(r)}</td>`).join("") + "</tr>").join("") + "</tbody></table>";
}

/* Cabecera y pie, iguales en todas las páginas. */
const NAV = [["index.html", "Esta semana"], ["mercado.html", "Clasificación"], ["historial.html", "Historial"],
  ["como-funciona.html", "Cómo funciona"], ["resultados.html", "Resultados y límites"], ["aprende.html", "Aprende"]];
(function chrome() {
  const here = (location.pathname.split("/").pop() || "index.html");
  const top = document.createElement("header");
  top.className = "top";
  top.innerHTML = `<div class="in"><a class="brand" href="index.html${Q}">BrAInstein</a><nav aria-label="Secciones">` +
    NAV.map(([h, t]) => `<a href="${h}${Q}"${h === here ? ' aria-current="page"' : ""}>${t}</a>`).join("") + "</nav></div>";
  document.body.prepend(top);
  const foot = document.createElement("footer");
  foot.className = "foot";
  foot.innerHTML = `<p>BrAInstein es un experimento público: un programa que aplica reglas fijas a una cartera simulada, sin bróker y sin dinero.
    Decide cada fin de semana, con velas semanales y el mercado cerrado.
    Lo que aquí se publica es información general: no tiene en cuenta tu situación y no es asesoramiento personalizado.
    Invertir en bolsa puede hacerte perder dinero, y los resultados pasados, y más aún los simulados, no anticipan los futuros.</p>
    <nav aria-label="Más información"><a href="quien.html${Q}">Quién está detrás y avisos</a><a href="versiones.html${Q}">Registro de cambios</a>
    <a href="avisos.xml">Resumen semanal por RSS</a><a href="${REPO}">Código y datos en GitHub</a></nav>`;
  document.body.append(foot);
})();

function demoBanner(el, hasData) {
  $(el).innerHTML = DEMO
    ? `<div class="banner">Estás viendo datos inventados, solo para enseñar cómo es la página. <a href="${location.pathname.split("/").pop() || "index.html"}">Ver los datos reales</a></div>`
    : hasData ? "" : `<div class="banner">Aquí todavía hay pocos datos: el sistema acaba de empezar. <a href="?demo">Ver esta página con datos de ejemplo</a></div>`;
}

/* Ancho de dibujo: el del hueco disponible, para que el texto no encoja en el móvil. */
const fitW = (box, max, min = 300) => { const w = box.clientWidth || 0; return w ? Math.max(min, Math.min(max, Math.round(w))) : max; };

/* Tooltip compartido por los gráficos. */
function tipBox(box) {
  let tip = box.querySelector(".tip");
  if (!tip) { tip = document.createElement("div"); tip.className = "tip"; box.append(tip); }
  return tip;
}
function placeTip(tip, box, svg, cx, W) {
  const r = svg.getBoundingClientRect(), left = cx / W * r.width;
  tip.style.display = "block";
  tip.style.left = Math.max(0, left > r.width * 0.6 ? left - tip.offsetWidth - 12 : left + 12) + "px";
  tip.style.top = "8px";
}

/* Dos líneas en base 100: el bot y el índice. */
function lineChart(box, curve, name = "Bot") {
  box = typeof box === "string" ? $(box) : box;
  const W = fitW(box, 1040), narrow = W < 560, H = narrow ? 250 : 340, m = { t: 14, r: narrow ? 10 : 70, b: 28, l: narrow ? 36 : 44 };
  const pts = curve.filter(p => p.bot != null);
  if (pts.length < 2) { box.innerHTML = '<div class="empty">La curva aparecerá cuando haya al menos dos días de registro.</div>'; return; }
  const t = pts.map(p => Date.parse(p.d)), vals = pts.flatMap(p => [p.bot, p.spy]).filter(v => v != null);
  let lo = Math.min(...vals, 100), hi = Math.max(...vals, 100);
  const pad = Math.max((hi - lo) * 0.08, 0.5); lo -= pad; hi += pad;
  const x = v => m.l + (v - t[0]) / (t[t.length - 1] - t[0]) * (W - m.l - m.r);
  const y = v => m.t + (hi - v) / (hi - lo) * (H - m.t - m.b);
  const step = [0.5, 1, 2, 5, 10, 20, 50, 100].find(s => (hi - lo) / s <= 6) || 200;
  let g = "";
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step)
    g += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" stroke="var(--${v === 100 ? "axis" : "grid"})"/>` +
         `<text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end" font-size="12" fill="var(--ink2)">${num(v, step < 1 ? 1 : 0)}</text>`;
  [0, Math.floor((pts.length - 1) / 2), pts.length - 1].forEach((i, k) =>
    g += `<text x="${x(t[i])}" y="${H - 8}" text-anchor="${["start", "middle", "end"][k]}" font-size="12" fill="var(--ink2)">${fechaCorta(pts[i].d)}</text>`);
  const path = key => pts.map((p, i) => p[key] == null ? "" : `${x(t[i]).toFixed(1)},${y(p[key]).toFixed(1)}`).filter(Boolean).join(" ");
  const last = pts[pts.length - 1];
  const ly = { bot: y(last.bot), spy: last.spy == null ? null : y(last.spy) };
  if (ly.spy != null && Math.abs(ly.bot - ly.spy) < 14) {
    const up = ly.bot <= ly.spy ? "bot" : "spy", dn = up === "bot" ? "spy" : "bot", mid = (ly.bot + ly.spy) / 2;
    ly[up] = mid - 7; ly[dn] = mid + 7;
  }
  const lab = (key, name) => ly[key] == null || narrow ? "" : `<text x="${W - m.r + 8}" y="${ly[key] + 4}" font-size="12.5" fill="var(--ink)">${name} ${num(last[key], 1)}</text>`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Evolución del bot y del S&P 500 en base 100">${g}
      <polyline points="${path("spy")}" fill="none" stroke="var(--spy)" stroke-width="2" stroke-linejoin="round"/>
      <polyline points="${path("bot")}" fill="none" stroke="var(--bot)" stroke-width="2" stroke-linejoin="round"/>
      ${lab("bot", name)}${lab("spy", "S&P")}
      <line class="cross" y1="${m.t}" y2="${H - m.b}" stroke="var(--axis)" visibility="hidden"/>
      <circle class="d-spy" r="4" fill="var(--spy)" stroke="var(--surface)" stroke-width="2" visibility="hidden"/>
      <circle class="d-bot" r="4" fill="var(--bot)" stroke="var(--surface)" stroke-width="2" visibility="hidden"/>
      <rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  const svg = box.querySelector("svg"), tip = tipBox(box), q = s => svg.querySelector(s);
  const show = v => [".cross", ".d-bot", ".d-spy"].forEach(s => q(s).setAttribute("visibility", v));
  q(".hit").addEventListener("pointermove", e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    let i = 0; t.forEach((v, k) => { if (Math.abs(x(v) - px) < Math.abs(x(t[i]) - px)) i = k; });
    const p = pts[i], cx = x(t[i]);
    show("visible"); q(".cross").setAttribute("x1", cx); q(".cross").setAttribute("x2", cx);
    q(".d-bot").setAttribute("cx", cx); q(".d-bot").setAttribute("cy", y(p.bot));
    if (p.spy == null) q(".d-spy").setAttribute("visibility", "hidden");
    else { q(".d-spy").setAttribute("cx", cx); q(".d-spy").setAttribute("cy", y(p.spy)); }
    tip.innerHTML = `<div style="color:var(--ink2)">${fechaCorta(p.d)}</div>
      <div><i style="background:var(--bot)"></i>${name} <b>${num(p.bot, 1)}</b></div>
      <div><i style="background:var(--spy)"></i>S&amp;P 500 <b>${num(p.spy, 1)}</b></div>
      <div style="color:var(--ink2)">Diferencia ${p.spy == null ? "—" : pct(p.bot - p.spy, 1).replace(" %", " pt")}</div>`;
    placeTip(tip, box, svg, cx, W);
  });
  q(".hit").addEventListener("pointerleave", () => { show("hidden"); tip.style.display = "none"; });
}

/* Velas japonesas semanales con media de 30 semanas, niveles y ejecuciones.
   d = { candles: [[fecha, apertura, máximo, mínimo, cierre]], sma: [], stages?: [], stop?, stops?: [], zone?,
         events?: [{date, side, price, qty, why}] }
   o = { h, log, lines: [{y, label, color, dash}], notes: [{date, text}], cur } */
function candleChart(box, d, o = {}) {
  box = typeof box === "string" ? $(box) : box;
  const rows = d.candles || [], n = rows.length;
  if (n < 2) { box.innerHTML = '<div class="empty">Sin datos de precio.</div>'; return; }
  const W0 = o.w || 720, W = fitW(box, W0), H = Math.round((o.h || 300) * Math.max(0.72, Math.min(1, W / W0 + 0.12)));
  const m = { t: o.stages === false || !d.stages ? 12 : 26, r: W < 480 ? 52 : 66, b: 24, l: 6 };
  const cur = o.cur || "$";
  const lines = (o.lines || []).slice();
  if (d.zone != null) lines.push({ y: d.zone, label: "Resistencia rota", color: "var(--ink2)" });
  if (d.stop != null) lines.push({ y: d.stop, label: "Stop", color: "var(--spy)", dash: "5 4" });
  const sma = d.sma || [];
  const all = rows.flatMap(r => [r[2], r[3]]).concat(sma, d.stops || [], lines.map(l => l.y)).filter(v => v != null && v > 0);
  let lo = Math.min(...all), hi = Math.max(...all);
  const f = o.log ? Math.log : v => v;
  const span = f(hi) - f(lo) || 1, a = f(lo) - span * 0.05, b = f(hi) + span * 0.05;
  const cw = (W - m.l - m.r) / n, bw = Math.max(1.5, Math.min(11, cw * 0.62));
  const x = i => m.l + cw * (i + 0.5), y = v => m.t + (b - f(v)) / (b - a) * (H - m.t - m.b);
  let g = "";

  if (d.stages && o.stages !== false) {           // franjas de fase
    let s = 0;
    for (let i = 1; i <= n; i++) if (i === n || d.stages[i] !== d.stages[s]) {
      const st = d.stages[s], x0 = m.l + cw * s, w = cw * (i - s);
      const fill = st === 2 ? "var(--up)" : st === 4 ? "var(--down)" : st === 3 ? "var(--spy)" : "var(--ink2)";
      if (st) g += `<rect x="${x0}" y="${m.t}" width="${w}" height="${H - m.t - m.b}" fill="${fill}" opacity="${st === 1 ? 0.04 : 0.08}"/>` +
        (w > (o.bands ? 96 : 44) ? `<text x="${x0 + 4}" y="${m.t - 8}" font-size="11.5" fill="${fill}" font-weight="500">${(o.bands && o.bands[st]) || "Fase " + st}</text>` : "");
      s = i;
    }
  }
  const ticks = 4;                                   // rejilla y precios a la derecha
  for (let k = 0; k <= ticks; k++) {
    const fv = a + (b - a) * (k + 0.5) / (ticks + 1), v = o.log ? Math.exp(fv) : fv, yy = y(v);
    g += `<line x1="${m.l}" x2="${W - m.r}" y1="${yy}" y2="${yy}" stroke="var(--grid)"/>` +
         `<text x="${W - m.r + 6}" y="${yy + 4}" font-size="11.5" fill="var(--ink2)">${num(v, v < 20 ? 2 : v < 1000 ? 1 : 0)}</text>`;
  }
  const idx = [0, Math.floor((n - 1) / 2), n - 1];   // fechas
  idx.forEach((i, k) => g += `<text x="${k === 0 ? m.l : k === 1 ? x(i) : W - m.r}" y="${H - 7}" text-anchor="${["start", "middle", "end"][k]}" font-size="11.5" fill="var(--ink2)">${fechaCorta(rows[i][0])}</text>`);

  const smaPts = sma.map((v, i) => v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`).filter(Boolean).join(" ");
  if (smaPts) g += `<polyline points="${smaPts}" fill="none" stroke="var(--bot)" stroke-width="2" stroke-linejoin="round"/>`;

  rows.forEach((r, i) => {                           // velas: hueca si sube, llena si baja
    if (r[1] == null || r[4] == null) return;
    const up = r[4] >= r[1], col = up ? "var(--up)" : "var(--down)";
    const y1 = y(Math.max(r[1], r[4])), y2 = y(Math.min(r[1], r[4])), h = Math.max(1, y2 - y1);
    g += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(r[2])}" y2="${y(r[3])}" stroke="${col}" stroke-width="1"/>` +
         `<rect x="${x(i) - bw / 2}" y="${y1}" width="${bw}" height="${h}" fill="${up ? "var(--surface)" : col}" stroke="${col}" stroke-width="1"/>`;
  });

  if (d.stops) {                                     // stop que va subiendo, en escalones
    let path = "", on = false;
    d.stops.forEach((v, i) => {
      if (v == null) { on = false; return; }
      path += `${on ? "L" : "M"}${(x(i) - cw / 2).toFixed(1)},${y(v).toFixed(1)} L${(x(i) + cw / 2).toFixed(1)},${y(v).toFixed(1)} `; on = true;
    });
    g += `<path d="${path}" fill="none" stroke="var(--spy)" stroke-width="1.8" stroke-dasharray="5 4"/>`;
  }
  lines.forEach(l => {                               // niveles
    const yy = y(l.y);
    g += `<line x1="${m.l}" x2="${W - m.r}" y1="${yy}" y2="${yy}" stroke="${l.color}" stroke-width="1.5" ${l.dash ? `stroke-dasharray="${l.dash}"` : ""}/>` +
         `<text x="${W - m.r - 4}" y="${yy - 5}" text-anchor="end" font-size="11.5" fill="var(--ink)" paint-order="stroke" stroke="var(--surface)" stroke-width="3">${esc(l.label)} ${num(l.y)}</text>`;
  });

  const at = iso => { let i = rows.findIndex(r => r[0] >= String(iso).slice(0, 10)); return i < 0 ? n - 1 : i; };
  const byCandle = {};
  (d.events || []).forEach(e => {                     // compras (triángulo hacia arriba) y ventas (hacia abajo)
    const i = at(e.date), r = rows[i], buy = e.side === "buy";
    (byCandle[i] = byCandle[i] || []).push(e);
    const cy = buy ? y(r[3]) + 13 : y(r[2]) - 13, s = 6;
    g += buy
      ? `<path d="M${x(i)},${cy - s} l${s},${s * 1.6} h${-2 * s} z" fill="var(--bot)" stroke="var(--surface)" stroke-width="1.5"/>`
      : `<path d="M${x(i)},${cy + s} l${s},${-s * 1.6} h${-2 * s} z" fill="var(--ink)" stroke="var(--surface)" stroke-width="1.5"/>`;
  });
  (o.notes || []).forEach(t => {                      // anotaciones sobre una vela
    const i = at(t.date), r = rows[i], yy = Math.max(m.t + 12, y(r[2]) - 22), end = x(i) > W * 0.6;
    g += `<line x1="${x(i)}" x2="${x(i)}" y1="${yy + 4}" y2="${y(r[2]) - 3}" stroke="var(--ink2)"/>` +
         `<text x="${x(i) + (end ? 4 : -4)}" y="${yy}" text-anchor="${end ? "end" : "start"}" font-size="12" fill="var(--ink)" paint-order="stroke" stroke="var(--surface)" stroke-width="3">${esc(t.text)}</text>`;
  });

  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(o.label || "Velas semanales con la media de 30 semanas")}">${g}
    <line class="cross" y1="${m.t}" y2="${H - m.b}" stroke="var(--axis)" visibility="hidden"/>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${W - m.l - m.r}" height="${H - m.t - m.b}" fill="transparent"/></svg>`;
  const svg = box.querySelector("svg"), tip = tipBox(box), cross = svg.querySelector(".cross");
  svg.querySelector(".hit").addEventListener("pointermove", e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    const i = Math.max(0, Math.min(n - 1, Math.floor((px - m.l) / cw))), c = rows[i];
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    tip.innerHTML = `<div style="color:var(--ink2)">Semana del ${fechaCorta(c[0])}</div>
      <div>Apertura ${num(c[1])}, cierre <b>${num(c[4])}</b></div>
      <div>Máximo ${num(c[2])}, mínimo ${num(c[3])}</div>` +
      (sma[i] != null ? `<div><i style="background:var(--bot)"></i>Media de 30 semanas ${num(sma[i])}</div>` : "") +
      (d.stages && d.stages[i] ? `<div>${(o.bands && o.bands[d.stages[i]]) || "Fase " + d.stages[i]}</div>` : "") +
      (byCandle[i] || []).map(ev => `<div><b>${ev.side === "buy" ? "Compra" : "Venta"}</b> ${ev.qty != null ? num(ev.qty, 0) + " títulos " : ""}a ${num(ev.price)} ${cur}${ev.why ? " (" + esc(ev.why) + ")" : ""}</div>`).join("");
    placeTip(tip, box, svg, x(i), W);
  });
  svg.querySelector(".hit").addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.style.display = "none"; });
}

const CANDLE_LEGEND = `<div class="legend"><span><i style="background:var(--bot)"></i>Media de 30 semanas</span>
  <span><i class="dash"></i>Stop de pérdidas</span><span>▲ compra</span><span>▼ venta</span><span>Vela hueca: la semana cerró al alza</span></div>`;

/* Barras de valores por fase. */
function phaseBars(el, counts) {
  const total = [1, 2, 3, 4].reduce((s, k) => s + (counts[k] || 0), 0) || 1;
  const col = { 1: "var(--mute)", 2: "var(--up)", 3: "var(--spy)", 4: "var(--down)" };
  const name = { 1: "Fase 1, suelo", 2: "Fase 2, subida", 3: "Fase 3, techo", 4: "Fase 4, caída" };
  $(el).innerHTML = `<div class="bars">` + [1, 2, 3, 4].map(k => {
    const c = counts[k] || 0;
    return `<div class="bar"><span>${name[k]}</span><div class="track"><div class="fill" style="width:${c / total * 100}%;background:${col[k]}"></div></div>
      <span class="val">${c} (${num(c / total * 100, 0)} %)</span></div>`;
  }).join("") + "</div>";
}

const PHASE_NOTE = {
  1: "Fase 1 (suelo). El precio ronda una media de 30 semanas plana. El sistema puede comprar, con el riesgo normal.",
  2: "Fase 2 (subida). El precio está por encima de una media de 30 semanas que sube. El sistema compra con el riesgo normal.",
  3: "Fase 3 (techo). La media se ha aplanado tras una subida. Las compras nuevas arriesgan la mitad.",
  4: "Fase 4 (caída). El precio está por debajo de una media que baja. El sistema no abre posiciones nuevas.",
};
