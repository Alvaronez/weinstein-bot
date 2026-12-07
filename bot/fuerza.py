"""Segundo sistema: rotación por fuerza (R-F). Cartera simulada, sin bróker.

Cada fin de semana ordena los valores del S&P 500 por lo que han subido en 26 semanas (sin contar las 4 últimas),
compra los más fuertes mientras el índice esté sobre su media de 40 semanas y vende los que salen del tercio
más fuerte. Las órdenes se ejecutan, en la simulación, a la apertura de la sesión siguiente.

Este módulo solo contiene la lógica; la entrada y salida de datos está en run_fuerza.py.
"""
import numpy as np
import pandas as pd

DEFAULT = {
    "capital": 100000.0,     # dinero ficticio con el que arranca la cartera
    "positions": 20,         # número máximo de valores
    "look": 26,              # semanas de subida que se miden
    "skip": 4,               # semanas más recientes que no cuentan
    "trend": 30,             # media semanal que el valor debe superar para comprarse
    "buy_pct": 0.10,         # se compra solo entre este tramo más fuerte de la lista
    "exit_pct": 0.33,        # se vende al salir de este tramo
    "regime_ma": 40,         # media semanal del índice
    "regime_band": 0.02,     # banda alrededor de esa media
    "cap": 0.075,            # peso al que se recorta una posición…
    "trim_over": 1.25,       # …cuando supera cap × trim_over
    "cost": 0.0005,          # coste por operación
}


def params(cfg: dict | None) -> dict:
    return {**DEFAULT, **((cfg or {}).get("fuerza") or {})}


def new_state(today: str, p: dict) -> dict:
    return {"start": today, "cash": float(p["capital"]), "positions": {}, "pending": [], "week": "",
            "risk_on": True, "equity": [], "fills": [], "trades": [], "weeks": [], "seq": 0}


# ----------------------------------------------------------------- señales

def regime(index_close: pd.Series, p: dict) -> dict:
    """Filtro de mercado con banda: se abre por encima de media × (1 + banda) y se cierra por debajo de
    media × (1 − banda). Se recorre toda la serie para que el estado no dependa de ejecuciones anteriores."""
    sma = index_close.rolling(p["regime_ma"], min_periods=p["regime_ma"]).mean()
    on, band = True, p["regime_band"]
    for c, m in zip(index_close.to_numpy(float), sma.to_numpy(float)):
        if np.isfinite(m):
            on = bool(c > m * (1 - band if on else 1 + band))
    c, m = float(index_close.iloc[-1]), float(sma.iloc[-1])
    return {"risk_on": on, "close": round(c, 2), "sma": round(m, 2), "dist_pct": round((c / m - 1) * 100, 2),
            "opens_above": round(m * (1 + band), 2), "closes_below": round(m * (1 - band), 2)}


def ranking(closes: pd.DataFrame, members: list[str], p: dict) -> list[dict]:
    """Clasificación por fuerza, de más a menos. closes: semanas × valores, hasta el último viernes completo."""
    need = p["look"] + p["skip"] + 1
    rows = []
    for s in members:
        if s not in closes.columns:
            continue
        c = closes[s].dropna()
        if len(c) < max(need, p["trend"]) or c.index[-1] != closes.index[-1]:
            continue
        jumps = c.pct_change().abs().tail(52).max()     # datos sospechosos o valores disparatados: fuera
        if np.isfinite(jumps) and jumps > 0.8:
            continue
        score = float(c.iloc[-1 - p["skip"]] / c.iloc[-1 - p["skip"] - p["look"]] - 1)
        sma = float(c.tail(p["trend"]).mean())
        if not np.isfinite(score):
            continue
        rows.append({"symbol": s, "score": round(score * 100, 1), "above": bool(c.iloc[-1] > sma),
                     "over_sma_pct": round((float(c.iloc[-1]) / sma - 1) * 100, 1)})
    rows.sort(key=lambda r: -r["score"])
    for k, r in enumerate(rows):
        r["rank"] = k + 1
    return rows


def equity(state: dict, prices: dict) -> float:
    return state["cash"] + sum(q["qty"] * prices.get(s, q["ref_px"]) for s, q in state["positions"].items())


def decide(state: dict, rank: list[dict], risk_on: bool, prices: dict, p: dict) -> list[dict]:
    """Órdenes de la semana: ventas, recortes y compras, en ese orden. prices: último cierre de cada valor."""
    n = len(rank)
    pos = {r["symbol"]: r for r in rank}
    eq = equity(state, prices)
    orders, cash, held = [], state["cash"], dict(state["positions"])

    for s, q in state["positions"].items():
        r = pos.get(s)
        value = q["qty"] * prices.get(s, q["ref_px"])
        if r is None:
            why = "Ya no está en la clasificación (ha salido del índice o no tiene datos)"
        elif r["rank"] / n > p["exit_pct"]:
            why = f"Ha salido del tercio más fuerte: puesto {r['rank']} de {n}"
        else:
            w = value / eq
            if w > p["cap"] * p["trim_over"]:
                frac = 1 - p["cap"] / w
                orders.append({"symbol": s, "side": "sell", "qty": q["qty"] * frac, "kind": "recorte",
                               "reason": f"Pesa un {w * 100:.1f} % de la cartera: se recorta al "
                                         f"{p['cap'] * 100:g} %".replace(".", ",")})
                cash += value * frac * (1 - p["cost"])
            continue
        orders.append({"symbol": s, "side": "sell", "qty": q["qty"], "kind": "venta", "reason": why})
        cash += value * (1 - p["cost"])
        del held[s]

    if risk_on:
        target = eq / p["positions"]
        for r in rank:
            if len(held) >= p["positions"] or r["rank"] / n > p["buy_pct"]:
                break
            s = r["symbol"]
            if s in state["positions"] or s in held or not r["above"] or s not in prices:
                continue
            value = min(target, cash / (1 + p["cost"]))
            if value < 0.25 * target:
                break
            orders.append({"symbol": s, "side": "buy", "value": round(value, 2), "kind": "compra",
                           "reason": f"Puesto {r['rank']} de {n} por fuerza ({r['score']:+.1f} % en "
                                     f"{p['look']} semanas) y por encima de su media de {p['trend']} semanas"
                                     .replace(".", ",")})
            held[s] = True
            cash -= value * (1 + p["cost"])
    return orders


# ----------------------------------------------------------------- cartera simulada

def adjust_splits(state: dict, close_at) -> list[str]:
    """Yahoo reescribe los precios pasados tras un split. Si el cierre guardado de una posición ya no coincide
    con el que hoy da la serie para esa misma fecha, se ajustan los títulos. close_at(símbolo, fecha) → precio."""
    changed = []
    for s, q in state["positions"].items():
        now = close_at(s, q["ref_date"])
        if not now or not q.get("ref_px"):
            continue
        ratio = now / q["ref_px"]
        if abs(ratio - 1) > 0.02:
            q["qty"] /= ratio
            q["entry_px"] *= ratio
            q["ref_px"] = now
            changed.append(s)
    return changed


def fill(state: dict, opens: dict, p: dict) -> list[dict]:
    """Ejecuta las órdenes pendientes cuya primera sesión posterior ya tiene apertura.
    opens: {símbolo: (fecha, apertura)} de la primera sesión posterior a la decisión. Las ventas van primero."""
    done, left = [], []
    for o in sorted(state["pending"], key=lambda o: o["side"] != "sell"):
        got = opens.get(o["symbol"])
        if not got or got[0] <= o["after"]:
            left.append(o)
            continue
        date, px = got
        if o["side"] == "sell":
            q = state["positions"].get(o["symbol"])
            if not q:
                continue
            qty = min(o["qty"], q["qty"])
            state["cash"] += qty * px * (1 - p["cost"])
            q["qty"] -= qty
            if q["qty"] <= 1e-9 or o["kind"] == "venta":
                del state["positions"][o["symbol"]]
                state["trades"].append({"symbol": o["symbol"], "entry_date": q["entry_date"], "exit_date": date,
                                        "entry": round(q["entry_px"], 2), "exit": round(px, 2),
                                        "result_pct": round((px / q["entry_px"] - 1) * 100, 2),
                                        "reason": o["reason"]})
        else:
            value = min(o["value"], state["cash"] / (1 + p["cost"]))
            if value <= 0 or o["symbol"] in state["positions"]:
                continue
            qty = value / px
            state["cash"] -= value * (1 + p["cost"])
            state["positions"][o["symbol"]] = {"qty": qty, "entry_px": px, "entry_date": date,
                                               "ref_px": px, "ref_date": date}
        f = {"date": date, "symbol": o["symbol"], "side": o["side"], "kind": o["kind"],
             "qty": round(qty, 4), "price": round(px, 2)}
        state["fills"].append(f)
        done.append(f)
    state["pending"] = left
    return done


def credit_dividends(state: dict, dividends: dict) -> float:
    """Abona los dividendos de las posiciones abiertas. dividends: {símbolo: [(fecha, importe por título)]}."""
    total = 0.0
    for s, q in state["positions"].items():
        since = q.get("div_date", q["entry_date"])
        for date, amount in sorted(dividends.get(s, [])):
            if date > since:
                total += q["qty"] * amount
                q["div_date"] = date
    state["cash"] += total
    return total


def mark(state: dict, closes: dict, date: str) -> float:
    """Valora la cartera con el último cierre y apunta el punto de la curva (uno por fecha)."""
    for s, q in state["positions"].items():
        if s in closes:
            q["ref_px"], q["ref_date"] = closes[s][1], closes[s][0]
    eq = equity(state, {s: v[1] for s, v in closes.items()})
    state["equity"] = [e for e in state["equity"] if e["d"] != date] + [{"d": date, "eq": round(eq, 2)}]
    state["equity"].sort(key=lambda e: e["d"])
    return eq


# ----------------------------------------------------------------- textos

def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " y " + items[-1]


def week_text(market: dict, orders: list[dict], state: dict, eq: float, n_ranked: int, p: dict) -> list[str]:
    side = "por encima" if market["dist_pct"] >= 0 else "por debajo"
    dist = f"{abs(market['dist_pct']):.1f}".replace(".", ",")
    if market["risk_on"]:
        first = (f"El S&P 500 está un {dist} % {side} de su media de {p['regime_ma']} semanas y el filtro de "
                 "mercado está abierto: el sistema puede comprar.")
    else:
        first = (f"El S&P 500 está un {dist} % {side} de su media de {p['regime_ma']} semanas y el filtro de "
                 "mercado está cerrado: el sistema no compra hasta que el índice la supere en un "
                 f"{p['regime_band'] * 100:g} %.")
    parts = []
    for kind, label in (("compra", "compra de"), ("venta", "venta de"), ("recorte", "recorte de")):
        syms = [o["symbol"] for o in orders if o["kind"] == kind]
        if syms:
            parts.append(f"{label} {_join(syms)}")
    second = (f"Hay {len(orders)} {'orden' if len(orders) == 1 else 'órdenes'} para la próxima apertura: "
              + "; ".join(parts) + ".") if orders else "No hay órdenes esta semana."
    inv = (1 - state["cash"] / eq) * 100 if eq else 0
    k = len(state["positions"])
    third = (f"La cartera tiene {k} {'posición' if k == 1 else 'posiciones'} y el {inv:.0f} % del capital "
             f"invertido. Se clasificaron {n_ranked} valores.")
    return [first, second, third]


def feed(weeks: list[dict], url: str) -> str:
    """Fuente RSS 2.0 con el resumen de cada semana: la forma de recibir avisos sin dar ningún dato."""
    import datetime as dt
    from xml.sax.saxutils import escape
    url = url.rstrip("/") + "/"
    items = []
    for w in weeks[:30]:
        d = dt.datetime.fromisoformat(w["date"]).replace(hour=9, tzinfo=dt.timezone.utc) + dt.timedelta(days=1)
        body = " ".join(w["text"])
        if w.get("orders"):
            body += " Órdenes: " + "; ".join(f"{o['symbol']}: {o['kind']}" for o in w["orders"]) + "."
        items.append(
            f"<item><title>{escape('Semana del ' + w['date'] + ': ' + w['text'][1])}</title>"
            f"<link>{url}historial.html#{w['date']}</link><guid isPermaLink=\"false\">fuerza-{w['date']}</guid>"
            f"<pubDate>{d.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
            f"<description>{escape(body)}</description></item>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
            "<title>Rotación por fuerza: resumen semanal</title>"
            f"<link>{url}</link><description>Lo que decide cada fin de semana un sistema de inversión con reglas "
            "públicas. Cartera simulada. No es asesoramiento.</description><language>es</language>"
            + "".join(items) + "</channel></rss>\n")


def order_label(o: dict) -> str:
    if o["kind"] == "compra":
        return f"Compra en la apertura por {o['value']:,.0f} $".replace(",", ".")
    if o["kind"] == "recorte":
        return "Recorte en la apertura"
    return "Venta de toda la posición en la apertura"
