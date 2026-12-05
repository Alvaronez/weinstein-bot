"""Genera docs/demo/: datos inventados para ver la web con contenido (…/?demo). Semilla fija.

    python -m tools.make_demo

El ejemplo es deliberadamente modesto: queda por debajo del índice, con menos vaivén.
"""
import datetime as dt, json, math, random, pathlib, sys
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1] / "docs" / "demo")
(out / "velas").mkdir(parents=True, exist_ok=True)
rnd = random.Random(7)
END = dt.date(2026, 11, 20)                       # último viernes del ejemplo
def fridays(n): return [(END - dt.timedelta(weeks=n - 1 - i)).isoformat() for i in range(n)]

def series(path, vol=0.022, n=110):
    """path: lista de (semanas, deriva semanal). Devuelve velas y media de 30."""
    drift = [d for w, d in path for _ in range(w)][-n:]
    drift = [0.0] * (n - len(drift)) + drift
    c, rows = 100.0, []
    for d in drift:
        o = c * (1 + rnd.gauss(0, vol / 4)); c2 = o * (1 + d + rnd.gauss(0, vol))
        h = max(o, c2) * (1 + abs(rnd.gauss(0, vol / 2))); l = min(o, c2) * (1 - abs(rnd.gauss(0, vol / 2)))
        rows.append([o, h, l, c2]); c = c2
    return rows

def pack(rows, last_price, keep=80):
    k = last_price / rows[-1][3]
    rows = [[round(v * k, 2) for v in r] for r in rows]
    closes = [r[3] for r in rows]
    sma = [round(sum(closes[i - 29:i + 1]) / 30, 2) if i >= 29 else None for i in range(len(rows))]
    f = fridays(len(rows))
    return {"candles": [[f[i]] + rows[i] for i in range(len(rows))][-keep:], "sma": sma[-keep:]}

def week_low(v, date):  return next(c for c in v["candles"] if c[0] >= date)

BASE = [(40, -0.004), (30, 0.0005)]
SPEC = {  # símbolo: (trayectoria, precio final, fase)
 "EJEMPLO1": (BASE + [(2, 0.06), (38, 0.004)], 134.0, 2),
 "EJEMPLO2": (BASE + [(22, 0.0), (2, 0.05), (16, -0.004)], 58.4, 2),
 "EJEMPLO3": (BASE + [(8, 0.012), (22, 0.006), (10, 0.0)], 212.3, 3),
 "EJEMPLO4": (BASE + [(34, 0.001), (2, 0.045), (4, 0.004)], 41.2, 2),
 "EJEMPLO5": (BASE + [(30, 0.0), (2, 0.05), (8, 0.003)], 87.5, 2),
 "EJEMPLO6": (BASE + [(10, 0.0), (2, 0.05), (10, 0.012), (12, -0.012), (6, -0.004)], 63.0, 4),
 "EJEMPLO7": (BASE + [(14, 0.0), (2, 0.05), (4, -0.03), (20, -0.003)], 24.1, 4),
 "EJEMPLO8": (BASE + [(2, 0.05), (20, 0.014), (10, 0.002), (8, -0.01)], 151.0, 3),
}
V = {s: pack(series(p), px) for s, (p, px, st) in SPEC.items()}
def ev(sym, date, side, qty, why=""):
    c = week_low(V[sym], date); price = round((c[2] + c[3]) / 2 if side == "buy" else (c[3] + c[4]) / 2, 2)
    return {"date": date, "side": side, "qty": qty, "price": price, "why": why}

F110 = fridays(110)
def D(i): return (dt.date.fromisoformat(F110[i]) - dt.timedelta(days=2)).isoformat()
EV = {
 "EJEMPLO1": [ev("EJEMPLO1", D(71), "buy", 60), ev("EJEMPLO1", D(80), "buy", 20)],
 "EJEMPLO2": [ev("EJEMPLO2", D(93), "buy", 150)],
 "EJEMPLO3": [ev("EJEMPLO3", D(74), "buy", 40), ev("EJEMPLO3", D(109), "sell", 20, "Venta por debilidad")],
 "EJEMPLO6": [ev("EJEMPLO6", D(81), "buy", 110), ev("EJEMPLO6", D(97), "sell", 28, "Venta por debilidad"), ev("EJEMPLO6", D(102), "sell", 82, "Stop")],
 "EJEMPLO7": [ev("EJEMPLO7", D(85), "buy", 300), ev("EJEMPLO7", D(88), "sell", 300, "Stop")],
 "EJEMPLO8": [ev("EJEMPLO8", D(71), "buy", 50), ev("EJEMPLO8", D(78), "buy", 25), ev("EJEMPLO8", D(105), "sell", 75, "Stop")],
}
STOP = {"EJEMPLO1": 118.2, "EJEMPLO2": 52.9, "EJEMPLO3": 196.4, "EJEMPLO4": 36.9, "EJEMPLO5": 79.8}
for s, v in V.items():
    json.dump({"symbol": s, "date": "2026-11-21", **v, "stop": STOP.get(s), "zone": None, "events": EV.get(s, [])},
              open(out / "velas" / f"{s}.json", "w"), ensure_ascii=False, separators=(",", ":"))

def trip(sym):
    b = [e for e in EV[sym] if e["side"] == "buy"]; s = [e for e in EV[sym] if e["side"] == "sell"]
    qb = sum(e["qty"] for e in b); cost = sum(e["qty"] * e["price"] for e in b); got = sum(e["qty"] * e["price"] for e in s)
    ab, as_ = cost / qb, got / qb
    days = (dt.date.fromisoformat(s[-1]["date"]) - dt.date.fromisoformat(b[0]["date"])).days
    return {"symbol": sym, "entry_date": b[0]["date"], "exit_date": s[-1]["date"], "buys": len(b), "qty": qb,
            "avg_buy": round(ab, 2), "avg_sell": round(as_, 2), "result_pct": round((as_ / ab - 1) * 100, 2),
            "pnl": round(got - cost, 2), "weeks": round(days / 7), "exit": s[-1]["why"]}
trips = sorted([trip(s) for s in ("EJEMPLO6", "EJEMPLO7", "EJEMPLO8")], key=lambda t: t["exit_date"], reverse=True)
json.dump(trips, open(out / "operaciones.json", "w"), ensure_ascii=False, indent=1)

def pos(sym, qty, weight, entry, analysis, stage):
    b = [e for e in EV[sym] if e["side"] == "buy"]; avg = sum(e["qty"] * e["price"] for e in b) / sum(e["qty"] for e in b)
    px = V[sym]["candles"][-1][4]
    return {"symbol": sym, "qty": qty, "avg": round(avg, 2), "price": px, "pnl_pct": round((px / avg - 1) * 100, 2),
            "weight_pct": weight, "stage": stage, "stop": STOP[sym], "entry_date": entry, "flags": [], "analysis": analysis}
positions = [
 pos("EJEMPLO1", 80, 10.3, EV["EJEMPLO1"][0]["date"], "Sigue en Fase 2, en tendencia alcista: cotiza por encima de su media de 30 semanas, que sigue subiendo, y se comporta mejor que el S&P 500. Esta semana el stop sube a 118,20 $, bajo el último mínimo relevante. Revisada el 21/11/2026.", 2),
 pos("EJEMPLO2", 150, 8.4, EV["EJEMPLO2"][0]["date"], "Sigue en Fase 2. Esta semana no ha dado ninguna señal: no hay que mover nada y el stop sigue en 52,90 $. Se vigila que mantenga la media de 30 semanas y su fuerza frente al índice. Revisada el 21/11/2026.", 2),
 pos("EJEMPLO3", 20, 4.1, EV["EJEMPLO3"][0]["date"], "Ha pasado a Fase 3: la media de 30 semanas se ha aplanado. Se ha vendido la mitad de la posición y el resto sigue con el stop en 196,40 $. Revisada el 21/11/2026.", 3),
]
# curva: resultado modesto, por debajo del índice, con menos vaivén
days, d = [], dt.date(2026, 5, 25)
while d <= END:
    if d.weekday() < 5: days.append(d)
    d += dt.timedelta(days=1)
bot = spy = 100.0; curve = []
for i, d in enumerate(days):
    if i:
        m = rnd.gauss(0.0006, 0.009); spy *= 1 + m; bot *= 1 + 0.45 * m + rnd.gauss(0.00003, 0.003)
    curve.append({"d": d.isoformat(), "bot": round(bot, 2), "spy": round(spy, 2)})
k = 106.1 / spy; kb = 103.4 / bot
for i, p in enumerate(curve):
    w = i / (len(curve) - 1); p["spy"] = round(p["spy"] * (1 + (k - 1) * w), 2); p["bot"] = round(p["bot"] * (1 + (kb - 1) * w), 2)
eq = 100000 * curve[-1]["bot"] / 100
orders = [
 {"symbol": "EJEMPLO4", "kind": "Compra a 41,61 $ · stop en 36,90 $", "reason": "Fase 2; rompió 39,80 (3 toques) esta semana con 2,4× de volumen; fuerza relativa +18,2; siguiente resistencia un 21 % más arriba"},
 {"symbol": "EJEMPLO5", "kind": "Compra en retroceso a 84,34 $ · stop en 79,80 $", "reason": "Fase 2; rompió 83,50 (4 toques) hace 3 semanas con 2,1× de volumen; fuerza relativa +27,5; subida libre"},
 {"symbol": "EJEMPLO1", "kind": "Subir el stop de pérdidas a 118,20 $", "reason": "Nuevo mínimo relevante por encima del anterior"},
 {"symbol": "EJEMPLO3", "kind": "Venta parcial (50 % de la posición)", "reason": "Ha pasado a Fase 3"},
]
analysis = {"date": "2026-11-21", "market": {"stage": 2, "trend_age": 31, "close": 612.4, "sma": 588.1, "slope_pct": 1.2, "mrs": 0, "vol_ratio": 0.9},
            "universe_size": 703, "week_orders": orders, "decisions": [], "rejected": [
              {"symbol": "EJEMPLO9", "market": "US", "reason": "ruptura de 55,10 esta semana sin volumen suficiente (1,3× la media, se exige 2,0×)"}],
            "reason_counts": {"no está en Fase 2": 371, "sin ruptura de resistencia en las últimas 6 semanas": 214, "ruptura sin volumen suficiente": 62},
            "europe_signals": [{"symbol": "EJEMPLO.DE", "entry": 143.2, "stop": 128.6, "currency": "€", "mrs": 14.8}]}
fills = sorted([{"date": e["date"], "symbol": s, "side": e["side"], "qty": e["qty"], "price": e["price"]} for s, es in EV.items() for e in es],
               key=lambda r: r["date"], reverse=True)
data = {"demo": True, "updated": "2026-11-21 08:20 UTC", "cash": round(eq * 0.772), "idle": None,
        "summary": {"start_date": curve[0]["d"], "last_date": curve[-1]["d"], "equity": round(eq), "start_equity": 100000,
                    "return_pct": round(curve[-1]["bot"] - 100, 2), "spy_return_pct": round(curve[-1]["spy"] - 100, 2),
                    "alpha_pct": round(curve[-1]["bot"] - curve[-1]["spy"], 2), "cagr_pct": None, "spy_cagr_pct": None, "days": 179, "weeks": 25},
        "curve": curve, "positions": positions, "orders": [], "trades": fills, "analysis": analysis}
json.dump(data, open(out / "data.json", "w"), ensure_ascii=False, separators=(",", ":"))

weeks = [
 {"date": "2026-11-21", "stage": 2, "text": ["El S&P 500 está en Fase 2 (subida): se compra con el riesgo normal.",
   "Hay 4 órdenes nuevas: compra de EJEMPLO4 y EJEMPLO5; venta parcial de EJEMPLO3; stop más alto en EJEMPLO1.",
   "La cartera tiene 3 posiciones y el 23 % del capital invertido. Se analizaron 703 valores y se descartaron 647 candidatos, la mayoría por: no está en Fase 2."],
  "orders": [{"symbol": o["symbol"], "kind": o["kind"], "reason": o["reason"]} for o in orders]},
 {"date": "2026-11-14", "stage": 2, "text": ["El S&P 500 está en Fase 2 (subida): se compra con el riesgo normal.",
   "No hay órdenes nuevas: no se compra, no se vende y no se mueve ningún stop.",
   "La cartera tiene 3 posiciones y el 25 % del capital invertido. Se analizaron 703 valores y se descartaron 655 candidatos, la mayoría por: no está en Fase 2."], "orders": []},
 {"date": "2026-11-07", "stage": 2, "text": ["El S&P 500 está en Fase 2 (subida): se compra con el riesgo normal.",
   "Hay 1 orden nueva: stop más alto en EJEMPLO2.",
   "La cartera tiene 3 posiciones y el 25 % del capital invertido. Se analizaron 703 valores y se descartaron 661 candidatos, la mayoría por: no está en Fase 2."],
  "orders": [{"symbol": "EJEMPLO2", "kind": "Subir el stop de pérdidas a 52,90 $", "reason": "Nuevo mínimo relevante por encima del anterior"}]},
]
json.dump(weeks, open(out / "semanas.json", "w"), ensure_ascii=False, indent=1)

items, counts = [], {1: 0, 2: 0, 3: 0, 4: 0}
fixed = {"EJEMPLO1": 2, "EJEMPLO2": 2, "EJEMPLO3": 3, "EJEMPLO4": 2, "EJEMPLO5": 2, "EJEMPLO6": 4, "EJEMPLO7": 4, "EJEMPLO8": 3, "EJEMPLO9": 2}
for i in range(1, 141):
    s = f"EJEMPLO{i}"; f = fixed.get(s) or rnd.choices([1, 2, 3, 4], [14, 42, 17, 27])[0]
    m = "EU" if i > 120 else "US"; g = "adr_europa" if 100 < i <= 112 else "adr_china" if 112 < i <= 120 else None
    dist = {1: rnd.uniform(-4, 4), 2: rnd.uniform(1, 28), 3: rnd.uniform(-5, 6), 4: rnd.uniform(-30, -1)}[f]
    r = round(dist * rnd.uniform(0.6, 1.4) + rnd.uniform(-6, 6), 2)
    if m == "US": counts[f] += 1
    items.append({"s": s + (".DE" if m == "EU" else ""), "m": m, "g": g, "f": f, "r": r, "d": round(dist, 1), "a": rnd.randint(1, 60), "c": round(rnd.uniform(8, 600), 2)})
json.dump({"date": "2026-11-21", "counts": counts, "items": items}, open(out / "fases.json", "w"), ensure_ascii=False, separators=(",", ":"))
print("ok", counts, [t["result_pct"] for t in trips], data["summary"]["return_pct"], data["summary"]["spy_return_pct"])
