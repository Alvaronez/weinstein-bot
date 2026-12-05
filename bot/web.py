"""Datos que la web necesita además de data.json (R-W7 a R-W9).

- semanas.json   resumen de cada ciclo semanal en frases llanas, el más reciente primero
- feed.xml       los mismos resúmenes como fuente RSS, para recibir avisos sin dar ningún dato
- fases.json     fase, fuerza relativa y distancia a la media de cada valor analizado
- velas/SYM.json velas semanales de las posiciones, las órdenes y las operaciones recientes
- operaciones.json  operaciones cerradas (de la primera compra a la última venta)
"""
import datetime as dt
import json
from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd

from . import strategy, universe
from .broker import to_yahoo

MAX_WEEKS = 104
CANDLES = 80

STAGE_TEXT = {
    1: "Fase 1 (suelo): se compra con el riesgo normal",
    2: "Fase 2 (subida): se compra con el riesgo normal",
    3: "Fase 3 (techo): las compras nuevas arriesgan la mitad",
    4: "Fase 4 (caída): no se abren posiciones",
}


def _join(items: list[str]) -> str:
    items = list(dict.fromkeys(items))
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " y " + items[-1]


def _bucket(kind: str) -> str:
    k = kind.lower()
    if k.startswith("venta por rotación, solo si"):
        return "condicional"
    if k.startswith(("salida total", "venta por rotación")):
        return "salida"
    if k.startswith(("venta parcial", "vender")):
        return "reduccion"
    if k.startswith("ampliar"):
        return "ampliacion"
    if k.startswith("subir el stop"):
        return "stop"
    return "compra"


def weekly_summary(analysis: dict, n_positions: int, invested_pct: float) -> dict:
    """Tres frases: cómo está el mercado, qué órdenes hay y cómo queda la cartera."""
    stage = analysis["market"]["stage"]
    groups: dict[str, list[str]] = {}
    for o in analysis.get("week_orders", []):
        groups.setdefault(_bucket(o["kind"]), []).append(o["symbol"])
    parts = []
    for key, label in (("compra", "compra de"), ("ampliacion", "ampliación de"), ("reduccion", "venta parcial de"),
                       ("salida", "venta total de"), ("stop", "stop más alto en")):
        if groups.get(key):
            parts.append(f"{label} {_join(groups[key])}")
    if parts:
        n = sum(len(set(v)) for k, v in groups.items() if k != "condicional")
        orders = (f"Hay {n} {'orden nueva' if n == 1 else 'órdenes nuevas'}: " + "; ".join(parts) + ".")
    else:
        orders = "No hay órdenes nuevas: no se compra, no se vende y no se mueve ningún stop."
    counts = analysis.get("reason_counts") or {}
    top = max(counts, key=counts.get) if counts else None
    discarded = sum(counts.values())
    text = [
        f"El S&P 500 está en {STAGE_TEXT.get(stage, 'una fase sin datos')}.",
        orders,
        (f"La cartera tiene {n_positions} {'posición' if n_positions == 1 else 'posiciones'} y el "
         f"{invested_pct:.0f} % del capital invertido. Se analizaron {analysis.get('universe_size', 0)} valores"
         + (f" y se descartaron {discarded} candidatos, la mayoría por: {top}." if top else ".")),
    ]
    return {"date": analysis["date"], "stage": stage, "text": text,
            "orders": [{"symbol": o["symbol"], "kind": o["kind"], "reason": o.get("reason", "")}
                       for o in analysis.get("week_orders", [])]}


def add_week(path: Path, entry: dict) -> list[dict]:
    weeks = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    weeks = [w for w in weeks if w["date"] != entry["date"]] + [entry]
    weeks = sorted(weeks, key=lambda w: w["date"], reverse=True)[:MAX_WEEKS]
    path.write_text(json.dumps(weeks, ensure_ascii=False, indent=1), encoding="utf-8")
    return weeks


def feed(weeks: list[dict], url: str) -> str:
    """Fuente RSS 2.0 con el resumen de cada semana."""
    url = url.rstrip("/") + "/"
    items = []
    for w in weeks[:30]:
        d = dt.datetime.fromisoformat(w["date"]).replace(hour=9, tzinfo=dt.timezone.utc)
        body = " ".join(w["text"])
        if w.get("orders"):
            body += " Órdenes: " + "; ".join(f"{o['symbol']}: {o['kind']}" for o in w["orders"]) + "."
        items.append(
            f"<item><title>{escape('Semana del ' + w['date'] + ': ' + w['text'][1])}</title>"
            f"<link>{url}historial.html#{w['date']}</link><guid isPermaLink=\"false\">brainstein-{w['date']}</guid>"
            f"<pubDate>{d.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
            f"<description>{escape(body)}</description></item>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
            "<title>BrAInstein: resumen semanal</title>"
            f"<link>{url}</link><description>Lo que decide cada fin de semana un sistema de inversión con reglas "
            "públicas. Cuenta de prueba. No es asesoramiento.</description><language>es</language>"
            + "".join(items) + "</channel></rss>\n")


def stages(analyzed: dict, markets: dict, date: str) -> dict:
    """Fase de cada valor del universo y recuento por fase de los operables."""
    items, counts = [], {1: 0, 2: 0, 3: 0, 4: 0}
    for t in sorted(markets):
        w = analyzed.get(t)
        if w is None:
            continue
        s = strategy.snapshot(w)
        if s["stage"] not in counts or s["close"] is None or s["sma"] is None:
            continue
        if markets[t] == "US":
            counts[s["stage"]] += 1
        items.append({"s": t, "m": markets[t], "g": universe.group_of(t), "f": s["stage"], "r": s["mrs"],
                      "d": round((s["close"] / s["sma"] - 1) * 100, 1), "a": s["trend_age"], "c": s["close"]})
    return {"date": date, "counts": counts, "items": items}


def candles(w: pd.DataFrame, n: int = CANDLES) -> dict:
    t = w.tail(n)

    def r(x):
        return None if pd.isna(x) else round(float(x), 2)

    return {"candles": [[d.strftime("%Y-%m-%d"), r(o), r(h), r(lo), r(c)]
                        for d, o, h, lo, c in zip(t.index, t["open"], t["high"], t["low"], t["close"])],
            "sma": [r(x) for x in t["sma"]]}


def _exit_reason(order: dict) -> str:
    cid = order.get("client_order_id") or ""
    if "-rot-" in cid:
        return "Rotación"
    if "-exit-" in cid:
        return "Fase 4"
    if "-red-" in cid:
        return "Venta por debilidad"
    return "Stop" if order.get("type") == "stop" else "Venta"


def round_trips(orders: list[dict]) -> tuple[list[dict], dict[str, list[dict]]]:
    """Operaciones cerradas (de la primera compra a quedarse a cero) y ejecuciones por valor."""
    fills = sorted((o for o in orders if o.get("filled_qty", 0) > 0 and o.get("filled_at")),
                   key=lambda o: o["filled_at"])
    trips, events, open_ = [], {}, {}
    for o in fills:
        sym, qty, px = o["symbol"], float(o["filled_qty"]), float(o["filled_avg_price"])
        events.setdefault(sym, []).append({"date": o["filled_at"][:10], "side": o["side"], "qty": qty,
                                           "price": round(px, 2), "why": _exit_reason(o) if o["side"] == "sell" else ""})
        t = open_.setdefault(sym, {"qty": 0.0, "bought": 0.0, "cost": 0.0, "sold": 0.0, "got": 0.0, "buys": 0,
                                   "entry": o["filled_at"][:10]})
        if o["side"] == "buy":
            t["qty"] += qty
            t["bought"] += qty
            t["cost"] += qty * px
            t["buys"] += 1
        else:
            t["qty"] -= qty
            t["sold"] += qty
            t["got"] += qty * px
            if t["qty"] <= 1e-6 and t["bought"] > 0:
                avg_buy, avg_sell = t["cost"] / t["bought"], t["got"] / t["sold"]
                days = (dt.date.fromisoformat(o["filled_at"][:10]) - dt.date.fromisoformat(t["entry"])).days
                trips.append({"symbol": sym, "entry_date": t["entry"], "exit_date": o["filled_at"][:10],
                              "buys": t["buys"], "qty": round(t["bought"], 4), "avg_buy": round(avg_buy, 2),
                              "avg_sell": round(avg_sell, 2), "result_pct": round((avg_sell / avg_buy - 1) * 100, 2),
                              "pnl": round(t["got"] - t["cost"], 2), "weeks": round(days / 7),
                              "exit": _exit_reason(o)})
                del open_[sym]
    return sorted(trips, key=lambda t: t["exit_date"], reverse=True), events


def write_trades(docs: Path, broker) -> tuple[list[dict], dict]:
    trips, events = round_trips(broker.closed_orders(500))
    (docs / "operaciones.json").write_text(json.dumps(trips, ensure_ascii=False, indent=1), encoding="utf-8")
    return trips, events


def write_weekly(docs: Path, analysis: dict, analyzed: dict, markets: dict, state: dict, broker, cfg: dict) -> None:
    """Todo lo que se publica tras un ciclo semanal real."""
    docs.mkdir(exist_ok=True)
    acct, positions = broker.account(), broker.positions()
    invested = sum(p["qty"] * p["current_price"] for p in positions) / acct["equity"] * 100 if acct["equity"] else 0
    weeks = add_week(docs / "semanas.json", weekly_summary(analysis, len(positions), invested))
    (docs / "feed.xml").write_text(feed(weeks, cfg.get("web", {}).get("url", "")), encoding="utf-8")
    (docs / "fases.json").write_text(
        json.dumps(stages(analyzed, markets, analysis["date"]), ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8")

    trips, events = write_trades(docs, broker)
    recent = (dt.date.fromisoformat(analysis["date"]) - dt.timedelta(weeks=26)).isoformat()
    wanted = ({p["symbol"] for p in positions} | {o["symbol"] for o in analysis.get("week_orders", [])}
              | {t["symbol"] for t in trips if t["exit_date"] >= recent})
    out = docs / "velas"
    out.mkdir(exist_ok=True)
    for sym in sorted(wanted):
        w = analyzed.get(to_yahoo(sym))
        if w is None:
            continue
        st = state.get("positions", {}).get(sym, {})
        pend = state.get("pending", {}).get(sym, {})
        data = {"symbol": sym, "date": analysis["date"], **candles(w),
                "stop": st.get("stop") or pend.get("stop"), "zone": st.get("zone") or pend.get("zone"),
                "events": events.get(sym, [])}
        (out / f"{sym}.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                                         encoding="utf-8")
