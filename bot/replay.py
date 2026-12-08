"""Repetición histórica de un valor: qué habría hecho el bot, semana a semana.

    python -m bot.replay --tickers "AAPL SAN.MC" --years 10

Usa las mismas funciones que el bot real (strategy.check_entry y strategy.manage). Cada viernes
solo ve los datos que existían hasta ese día; la semana siguiente se recorre día a día para
ejecutar las órdenes límite y los stops. Escribe docs/replay/<TICKER>.json para la web.
"""
import argparse
import datetime as dt
import json
import math

import pandas as pd

from . import config, data, strategy
from .broker import currency

WARMUP = 34   # 30 semanas para la media más 4 para conocer su pendiente
# motivos de descarte: una misma ruptura solo se anota otra vez si cambia de motivo
CATEGORIES = ["sin volumen", "fallida", "resistencia superior", "Fase 4", "tamaño", "por encima del precio"]


def _d(x) -> str:
    return pd.Timestamp(x).strftime("%Y-%m-%d")


def _num(x: float) -> str:
    return f"{x:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _snapshot(wt: pd.DataFrame, pos: dict, mstage: int) -> dict:
    """Estado del valor en la semana en que se detecta la Fase 3 (solo para analizar las reducciones)."""
    r = wt.iloc[-1]
    close = float(r["close"])
    since = wt[wt.index >= pd.Timestamp(pos["entry_date"]) - pd.Timedelta(days=6)]
    last8 = wt.iloc[-8:]
    chg = last8["close"].diff()
    up, down = last8["volume"][chg > 0].mean(), last8["volume"][chg < 0].mean()
    sma10 = float(wt["close"].iloc[-10:].mean())
    mrs = wt["mrs"]

    def num(x, nd=1):
        return None if pd.isna(x) else round(float(x), nd)
    return {"date": _d(wt.index[-1]), "close": round(close, 2), "mrs": num(r["mrs"]),
            "mrs_4w": num(r["mrs"] - mrs.iloc[-5]) if len(mrs) > 5 else None,
            "mrs_max": num(since["mrs"].max()), "rsi": num(r["rsi"]),
            "over_sma_pct": num((close / r["sma"] - 1) * 100), "over_sma10_pct": num((close / sma10 - 1) * 100),
            "slope_pct": num(r["slope"] * 100, 2), "vol_ratio": num(r["vol_ratio"]),
            "gain_pct": num((close / pos["avg"] - 1) * 100), "weeks": int(len(since)),
            "from_high_pct": num((close / float(since["close"].max()) - 1) * 100),
            "down_up_vol": num(down / up, 2) if up and up == up and down == down else None,
            "market_stage": mstage, "week_pct": num((close / float(wt["close"].iloc[-2]) - 1) * 100)}


def simulate(symbol: str, daily: pd.DataFrame, bench_daily: pd.DataFrame, cfg: dict, years: int = 10,
             today: dt.date | None = None, equity: float = 100_000.0) -> dict:
    today = today or dt.date.today()
    cur = currency(symbol)
    days = daily.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
    if symbol.endswith("-USD"):   # criptomonedas: solo sesiones de lunes a viernes, como el fondo cotizado que se operaría
        daily = daily[daily.index.dayofweek < 5]
        days = days[days.index.dayofweek < 5]
    if getattr(days.index, "tz", None) is not None:
        days.index = days.index.tz_localize(None)
    bw = data.to_weekly(bench_daily, today)
    w = strategy.analyze(data.to_weekly(daily, today), bw["close"], cfg)
    bench = strategy.analyze(bw, bw["close"], cfg)
    bstage = bench["stage"].reindex(w.index).ffill().fillna(0).astype(int)
    n = len(w)
    if n < WARMUP + 10:
        return {"symbol": symbol, "error": f"histórico insuficiente ({n} semanas)"}
    t0 = max(WARMUP, int(w.index.searchsorted(pd.Timestamp(today) - pd.DateOffset(years=years))))

    events, trades, stops = [], [], {}
    misses: list[dict] = []   # órdenes de compra nuevas no ejecutadas (solo en el volcado de pruebas)
    pos, seen, pending = None, {}, []
    armed = None   # señal con órdenes vivas que aún no se han ejecutado

    def log(date, kind, text, price=None):
        events.append({"date": _d(date), "type": kind, "text": text,
                       "price": None if price is None else round(float(price), 2)})

    def close_trade(date, how):
        nonlocal pos
        cost = sum(q * p for q, p in pos["buys"])
        got = sum(q * p for q, p in pos["sells"])
        qty = sum(q for q, _ in pos["buys"])
        avg_in, avg_out = cost / qty, got / qty
        risk = avg_in - pos["init_stop"]
        trades.append({
            "entry_date": _d(pos["entry_date"]), "exit_date": _d(date),
            "entry": round(avg_in, 2), "exit": round(avg_out, 2),
            "result_pct": round((avg_out / avg_in - 1) * 100, 1),
            "r_multiple": round((avg_out - avg_in) / risk, 1) if risk > 0 else None,
            "weeks": int(round((pd.Timestamp(date) - pd.Timestamp(pos["entry_date"])).days / 7)),
            "tranches": pos["tranches"], "adds": pos.get("adds", 0), "exit_reason": how,
            "invested_pct": round(cost / equity * 100, 1),
            "account_pct": round((got - cost) / equity * 100, 2),
            **pos["sig"],   # cómo era la señal: volumen, fuerza relativa, margen y distancia al stop
            "confirmed": pos.get("confirmed"),
        })
        if cfg.get("dump_paths"):
            trades[-1].update(init_stop=pos["init_stop"], flows=pos["flows"], marks=pos["marks"], red=pos.get("red"))
        pos = None

    for t in range(t0, n):
        wt, date = w.iloc[:t + 1], w.index[t]
        mstage = int(bstage.iloc[t])
        sells, buys, lsells = [], [], []   # lsells: ventas limitadas (solo en la prueba de promediado por zonas)

        # ---------- decisiones del fin de semana: posición abierta
        if pos:
            d = strategy.manage(wt, {"stop": pos["stop"], "entry_date": _d(pos["entry_date"]),
                                     "flags": pos["flags"], "zone": pos["zone"], "entry_price": pos["avg"],
                                     "init_stop": pos["init_stop"]}, cfg)
            pos["flags"] = d["flags"]
            why = "; ".join(r for r in d["reasons"] if not r.startswith("stop subido"))
            if d["action"] == "exit":
                sells.append(("salida", 1.0, why))
            else:
                if d["stop"] != pos["stop"]:
                    log(date, "stop_sube", f"El stop sube de {_num(pos['stop'])} a {_num(d['stop'])} {cur}", d["stop"])
                    pos["stop"] = d["stop"]
                if d["action"] == "reduce":
                    sells.append(("reduccion", d["fraction"], why))
                    if cfg.get("dump_paths") and "red" not in pos and "Fase 3" in why:
                        pos["red"] = _snapshot(wt, pos, mstage)   # cómo estaba el valor al detectar la Fase 3
            stops[_d(date)] = pos["stop"]
            last = wt.iloc[-1]   # marca semanal: cierre, stop, fuerza relativa, fase y distancia a la MM30
            pos["marks"].append([_d(date), round(float(last["close"]), 2), pos["stop"],
                                 None if pd.isna(last["mrs"]) else round(float(last["mrs"]), 1), int(last["stage"]),
                                 None if pd.isna(last["sma"]) else round((float(last["close"]) / float(last["sma"]) - 1) * 100, 1),
                                 round(float(last["open"]), 2)])   # apertura de la semana: precio de una venta el lunes

        # ---------- solo pruebas: el stop se ejecuta con el cierre semanal, no dentro de la semana
        if pos and cfg["stops"].get("on_close") and float(wt["close"].iloc[-1]) < pos["stop"] \
                and not any(k == "salida" for k, _, _ in sells):
            sells = [("salida", 1.0, "cierre semanal bajo el stop")]

        # ---------- compra anticipada (solo pruebas): revisión del fin de semana de la compra
        mode = cfg["entry"].get("mode", "cierre")
        if pos and pos.get("check"):
            pos["check"] = False
            rw = wt.iloc[-1]
            pos["sig"]["vol_ratio"] = None if pd.isna(rw["vol_ratio"]) else round(float(rw["vol_ratio"]), 1)
            pos["sig"]["mrs"] = None if pd.isna(rw["mrs"]) else round(float(rw["mrs"]), 1)
            how = cfg["entry"].get("confirm", "completa")
            pos["confirmed"] = strategy.confirmation(wt, cfg, pos["zone"], True)[0]
            ok, why_not = (True, "") if how == "ninguna" else strategy.confirmation(
                wt, cfg, pos["zone"], {"completa": True, "fuerza": "fuerza"}.get(how, False))
            if not ok and not any(k == "salida" for k, _, _ in sells):
                sells = [("salida", 1.0, f"ruptura no confirmada: {why_not}")]

        # ---------- decisiones del fin de semana: compras
        weak = pos is not None and any(f != "tp" for f in pos["flags"])   # "tp" es venta parcial con beneficio, no debilidad
        can_add = pos is not None and pos["tranches"] < 2 and not weak and not sells
        zone = pos["zone"] if pos else None
        if pos is not None:
            armed = None
        if mode == "anticipada" and pos is None:
            pf = cfg["entry"].get("pre_filter", "estricto")
            if pf in ("doble", "doble_cualquiera"):
                pre = strategy.double_top(wt, cfg, pf == "doble")
            else:
                pre = strategy.pre_breakout(wt, cfg, "nivel" if pf == "nivel" else pf == "estricto")
            if pre and mstage != 4:
                if pf in ("nivel", "doble", "doble_cualquiera"):   # tamaño completo según la fuerza estimada; admite escalones
                    full = strategy.position_size(equity, pre["trigger"], pre["stop"], cfg, mstage, pre["mrs_est"])
                    if full >= 1:
                        buys.append({"new": True, "kind": "ruptura", "trigger": pre["trigger"], "qty": full,
                                     "stop": pre["stop"], "zone": pre["level"], "full": full,
                                     "atr": float(wt["atr"].iloc[-1]),
                                     "sig": {"vol_ratio": None, "mrs": pre["mrs_est"], "room_pct": pre["room_pct"],
                                             "risk_pct": pre["risk_pct"], "mrs_est": pre["mrs_est"],
                                             "dist_pct": pre["dist_pct"], "mrs_now": pre["mrs_now"],
                                             "stage": pre["stage"], "kind": "ruptura",
                                             **{k: pre[k] for k in ("run_weeks", "age", "since_fail", "rs_max",
                                                                    "over_sma") if k in pre}}})
                else:
                    half = strategy.position_size(equity, pre["trigger"], pre["stop"], cfg, mstage) // 2
                    if half >= 1:
                        buys.append({"kind": "ruptura", "trigger": pre["trigger"], "qty": half, "stop": pre["stop"],
                                     "zone": pre["level"], "sig": {"vol_ratio": None, "mrs": None,
                                                                   "room_pct": pre["room_pct"], "risk_pct": pre["risk_pct"]}})
        elif pos is None or can_add:
            setup, reason, had = strategy.check_entry(wt, cfg)
            if armed and pos is None and (not had or not setup):
                motivo = reason if had else (f"el precio no retrocedió hasta {_num(armed['limit'])} {cur} "
                                             f"en {cfg['entry']['breakout_window_weeks']} semanas")
                log(date, "caducada", f"La señal sobre {_num(armed['level'])} queda sin compra: {motivo}")
                armed = None
            if had:
                bo = strategy.find_breakout(wt, cfg)
                key = (_d(wt.index[bo["index"]]), round(bo["level"], 2))
                half = 0
                if setup:
                    if mstage == 4 or (mstage == 3 and cfg["entry"].get("block_stage3")):
                        setup, reason = None, "S&P 500 en Fase 4: no se abren posiciones"
                    else:
                        full = strategy.position_size(equity, max(o["limit"] for o in setup["orders"]),
                                                      setup["stop"], cfg, mstage, setup.get("mrs"))
                        half = full if cfg["entry"].get("full_first") else full // 2   # full_first: solo pruebas
                        # entry.scale (solo pruebas): promediar al alza empezando con parte de la posición
                        half = max(1, int(half * {"oneil": 0.5, "tercios": 1 / 3, "zonas": 1 / 3}.get(cfg["entry"].get("scale"), 1.0)))
                        if half < 1:
                            setup, reason = None, "tamaño inferior a 1 título por compra"
                status = "orden" if setup else next((k for k in CATEGORIES if k in reason), reason)
                if seen.get(key) != status and pos is None:
                    seen[key] = status
                    if setup:
                        log(date, "senal", f"Señal de compra. {setup['reason']}. Stop inicial {_num(setup['stop'])} {cur}",
                            bo["level"])
                    else:
                        log(date, "descartada", f"Ruptura de {_num(bo['level'])} sin orden: {reason}", bo["level"])
                if setup and pos is None:
                    armed = {"level": bo["level"], "limit": min(o["limit"] for o in setup["orders"])}
                elif pos is None:
                    armed = None
                if setup and (pos is None or abs(bo["level"] / zone - 1) < 0.005):
                    for o in setup["orders"]:
                        if pos is None or o["kind"] == "retroceso":
                            buys.append({"new": pos is None, "kind": o["kind"], "limit": o["limit"], "qty": half,
                                         "stop": setup["stop"], "zone": bo["level"],
                                         "full": full, "atr": float(wt["atr"].iloc[-1]),
                                         "tp": setup.get("next_resistance"),
                                         "sig": {**{k: setup[k] for k in ("vol_ratio", "mrs", "room_pct", "risk_pct")},
                                                 **setup.get("extra", {})}})

        # ---------- ampliación (entry.pyramid): nueva ruptura confirmada con la posición ya protegida
        pyr = cfg["entry"].get("pyramid", 0)
        if pos is not None and pyr and pos.get("adds", 0) < pyr and not weak and not sells \
                and pos["stop"] >= pos["avg"] and mstage != 4:
            setup, _, _ = strategy.check_entry(wt, cfg)
            if setup and setup["weeks_ago"] == 0 and setup["zone"] > pos["zone"] * 1.005:
                limit = setup["orders"][0]["limit"]
                if limit > pos["stop"]:
                    qty = min(strategy.position_size(equity, limit, pos["stop"], cfg, mstage), pos["qty0"])
                    qty = min(qty, int((cfg["risk"]["max_position_pct"] * equity - pos["qty"] * limit) // limit))
                    if qty >= 1:
                        buys.append({"kind": "ampliación", "limit": limit, "qty": qty, "stop": pos["stop"],
                                     "zone": setup["zone"], "sig": {}})

        # ---------- promediar al alza (entry.scale, solo pruebas): añadir según avanza el precio
        scale = cfg["entry"].get("scale")
        if pos is not None and scale == "zonas" and pos.get("full") and not any(k == "salida" for k, _, _ in sells):
            # promediado por zonas (solo pruebas): un tercio tras la ruptura, otro en el retroceso al nivel roto
            # y otro junto a la media de 30 semanas; lo añadido se cierra cuando el precio vuelve al precio medio
            third = max(1, int(pos["full"] / 3))
            held = {a["k"] for a in pos["badds"]}
            l2 = round(pos["zone"] * (1 + cfg["entry"]["pullback_buffer"]), 2)
            l3 = round(float(wt["sma"].iloc[-1]) * 1.02, 2)
            if not weak and not sells and mstage != 4:
                if 2 not in held and l2 > pos["stop"]:
                    buys.append({"kind": "zona", "k": 2, "limit": l2, "qty": third, "stop": pos["stop"],
                                 "zone": pos["zone"], "sig": {}})
                if 3 not in held and pos["stop"] < l3 < l2:
                    buys.append({"kind": "zona", "k": 3, "limit": l3, "qty": third, "stop": pos["stop"],
                                 "zone": pos["zone"], "sig": {}})
            if pos["badds"]:
                lsells.append({"limit": round(pos["avg"], 2), "qty": pos["badds"][-1]["qty"], "add": pos["badds"][-1]})
            if cfg["entry"].get("zonas_tp") and pos.get("tp1") and not pos.get("tp_done"):
                lsells.append({"limit": pos["tp1"], "qty": max(1, pos["qty"] // 3), "tp": True})
        elif pos is not None and scale and not weak and not sells and mstage != 4 and pos.get("full"):
            e0, atr0 = pos["e0"], pos.get("atr0") or 0.0
            plan = {"oneil": [(e0 * 1.025, 0.30), (e0 * 1.05, 0.20)],
                    "tercios": [(e0 + atr0, 1 / 3), (e0 + 2 * atr0, 1 / 3)],
                    "tortuga": [(e0 + atr0, 0.5), (e0 + 2 * atr0, 0.5)]}[scale]
            k = pos.get("steps", 0)
            last_close = float(wt["close"].iloc[-1])
            if k < len(plan) and last_close >= plan[k][0]:
                limit = round(last_close * (1 + cfg["entry"]["confirm_buffer"]), 2)
                qty = min(int(pos["full"] * plan[k][1]),
                          int((cfg["risk"]["max_position_pct"] * equity - pos["qty"] * limit) // limit))
                if qty >= 1:
                    buys.append({"kind": "escalón", "limit": limit, "qty": qty, "stop": pos["stop"],
                                 "zone": pos["zone"], "sig": {}})

        # SOLO PARA PRUEBAS · venta de toda la posición con una orden limitada al alcanzar N veces el riesgo inicial
        tp_r = (cfg.get("exits") or {}).get("take_profit_r")
        if tp_r and pos is not None and not any(k == "salida" for k, _, _ in sells):
            e0 = pos["buys"][0][1]
            if e0 > pos["init_stop"]:
                lsells.append({"limit": round(e0 + tp_r * (e0 - pos["init_stop"]), 2), "qty": pos["qty"], "full": True})

        # ---------- la semana siguiente, día a día
        if t + 1 >= n:
            pending = [{"kind": b["kind"], "limit": b.get("limit", b.get("trigger")), "stop": b["stop"]} for b in buys]
            pending += [{"kind": k, "fraction": f, "reason": r} for k, f, r in sells]
            break
        week = days.loc[(days.index > date) & (days.index <= w.index[t + 1])]
        for i, (day, r) in enumerate(week.iterrows()):
            if i == 0 and pos:
                for kind, frac, why in sells:
                    qty = pos["qty"] if kind == "salida" else min(pos["qty"], max(1, math.floor(pos["qty"] * frac)))
                    pos["sells"].append((qty, float(r["open"])))
                    pos["flows"].append([_d(day), -qty, round(float(r["open"]), 4)])
                    pos["qty"] -= qty
                    pct = (r["open"] / pos["avg"] - 1) * 100
                    if kind == "salida" or pos["qty"] == 0:
                        log(day, "salida", f"Salida total a {_num(r['open'])} {cur} ({pct:+.1f} %): {why}", r["open"])
                        close_trade(day, "No confirmada" if why.startswith("ruptura no confirmada")
                                    else "Stop" if why.startswith("cierre semanal bajo")
                                    else "Ruptura fallida" if why.startswith("ruptura fallida")
                                    else "Sin avance" if why.startswith("sin avance")
                                    else "RSI" if why.startswith("RSI") else "Fase 4")
                        break
                    log(day, "reduccion", f"Venta del {frac:.0%} a {_num(r['open'])} {cur} ({pct:+.1f} %): {why}",
                        r["open"])
            for b in buys:
                if b.get("done"):
                    continue
                if "trigger" in b:   # stop de compra: se ejecuta al superar el nivel, o en la apertura si abre por encima
                    if r["high"] < b["trigger"]:
                        continue
                    price = float(max(r["open"], b["trigger"]))
                else:
                    if r["low"] > b["limit"]:
                        continue
                    price = float(min(r["open"], b["limit"]))
                b["done"] = True
                nombre = {"confirmación": "tras la ruptura confirmada", "ruptura": "al superar la resistencia"}.get(
                    b["kind"], "en el retroceso")
                if pos is None:
                    pos = {"qty": b["qty"], "avg": price, "stop": b["stop"], "init_stop": b["stop"],
                           "entry_date": day, "flags": [], "tranches": 1, "buys": [(b["qty"], price)], "sells": [],
                           "zone": b["zone"], "sig": dict(b["sig"]), "check": b["kind"] == "ruptura",
                           "flows": [[_d(day), b["qty"], round(price, 4)]], "marks": [], "qty0": b["qty"], "adds": 0,
                           "full": b.get("full"), "atr0": b.get("atr"), "e0": price, "steps": 0,
                           "tp1": b.get("tp"), "badds": [], "tp_done": False}
                    if cfg["entry"].get("full_first"):
                        pos["tranches"] = 2   # la primera compra ya lleva el tamaño completo
                    log(day, "compra", f"Compra 1 {nombre} a {_num(price)} {cur}. Stop en {_num(b['stop'])} {cur}", price)
                elif b["kind"] == "zona":
                    pos["avg"] = (pos["avg"] * pos["qty"] + price * b["qty"]) / (pos["qty"] + b["qty"])
                    pos["qty"] += b["qty"]
                    pos["badds"].append({"k": b["k"], "qty": b["qty"]})
                    pos["buys"].append((b["qty"], price))
                    pos["flows"].append([_d(day), b["qty"], round(price, 4)])
                    log(day, "compra", f"Promedio en la zona {b['k']} a {_num(price)} {cur}", price)
                elif b["kind"] in ("ampliación", "escalón"):
                    pos["avg"] = (pos["avg"] * pos["qty"] + price * b["qty"]) / (pos["qty"] + b["qty"])
                    pos["qty"] += b["qty"]
                    pos["adds" if b["kind"] == "ampliación" else "steps"] += 1
                    pos["zone"] = b["zone"]
                    pos["buys"].append((b["qty"], price))
                    pos["flows"].append([_d(day), b["qty"], round(price, 4)])
                    log(day, "compra", f"Ampliación tras una nueva ruptura a {_num(price)} {cur}", price)
                elif pos["tranches"] < 2:
                    pos["avg"] = (pos["avg"] * pos["qty"] + price * b["qty"]) / (pos["qty"] + b["qty"])
                    pos["qty"] += b["qty"]
                    pos["tranches"] = 2
                    pos["buys"].append((b["qty"], price))
                    pos["flows"].append([_d(day), b["qty"], round(price, 4)])
                    log(day, "compra", f"Compra 2 {nombre} a {_num(price)} {cur}", price)
            for ls in lsells:
                if ls.get("done") or pos is None or r["high"] < ls["limit"]:
                    continue
                if ls.get("full"):
                    price = float(max(r["open"], ls["limit"]))
                    ls["done"] = True
                    pct = (price / pos["avg"] - 1) * 100
                    pos["sells"].append((pos["qty"], price))
                    pos["flows"].append([_d(day), -pos["qty"], round(price, 4)])
                    pos["qty"] = 0
                    log(day, "salida", f"Venta en el objetivo a {_num(price)} {cur} ({pct:+.1f} %)", price)
                    close_trade(day, "Objetivo")
                    for b_ in buys:
                        b_["done"] = True
                    break
                qty = min(ls["qty"], pos["qty"] - 1)
                if qty < 1:
                    continue
                price = float(max(r["open"], ls["limit"]))
                ls["done"] = True
                pos["sells"].append((qty, price))
                pos["flows"].append([_d(day), -qty, round(price, 4)])
                pos["qty"] -= qty
                if ls.get("tp"):
                    pos["tp_done"] = True
                    pos["stop"] = max(pos["stop"], round(pos["avg"], 2))
                    log(day, "reduccion", f"Venta de un tercio en la resistencia a {_num(price)} {cur}; stop al precio medio", price)
                else:
                    pos["badds"].remove(ls["add"])
                    log(day, "reduccion", f"Cierre de lo promediado al volver al precio medio ({_num(price)} {cur})", price)
            if pos and r["low"] <= pos["stop"] and not cfg["stops"].get("on_close"):
                price = float(min(r["open"], pos["stop"]))
                pct = (price / pos["avg"] - 1) * 100
                pos["sells"].append((pos["qty"], price))
                pos["flows"].append([_d(day), -pos["qty"], round(price, 4)])
                pos["qty"] = 0
                log(day, "stop", f"Salta el stop a {_num(price)} {cur} ({pct:+.1f} %)", price)
                close_trade(day, "Stop")
                break
        if cfg.get("dump_paths"):   # órdenes de compra nuevas que no llegaron a ejecutarse esa semana
            for b_ in buys:
                if b_.get("new") and not b_.get("done"):
                    misses.append({"week": _d(date), "kind": b_["kind"], "mrs": b_["sig"].get("mrs"),
                                   "limit": b_.get("limit", b_.get("trigger")), "dist_pct": b_["sig"].get("dist_pct"),
                                   "mrs_est": b_["sig"].get("mrs_est")})

    last = w.iloc[-1]
    open_pos = None
    if pos:
        open_pos = {"entry_date": _d(pos["entry_date"]), "entry": round(pos["avg"], 2), "stop": pos["stop"],
                    "price": round(float(last["close"]), 2), "tranches": pos["tranches"],
                    "result_pct": round((float(last["close"]) / pos["avg"] - 1) * 100, 1)}
        if cfg.get("dump_paths"):
            open_pos.update(init_stop=pos["init_stop"], flows=pos["flows"], marks=pos["marks"], exit_date=None,
                            **pos["sig"])
    results = [x["result_pct"] for x in trades]
    wins = [x for x in results if x > 0]
    compound = 1.0
    for x in results:
        compound *= 1 + x / 100
    first_close = float(w["close"].iloc[t0])
    summary = {
        "trades": len(trades), "wins": len(wins),
        "avg_win_pct": round(sum(wins) / len(wins), 1) if wins else None,
        "avg_loss_pct": round(sum(x for x in results if x <= 0) / (len(results) - len(wins)), 1)
        if len(results) > len(wins) else None,
        "compound_pct": round((compound - 1) * 100, 1),
        "account_pct": round(sum(x["account_pct"] for x in trades), 2),
        "buy_hold_pct": round((float(last["close"]) / first_close - 1) * 100, 1),
        "weeks_invested": sum(x["weeks"] for x in trades),
        "weeks_total": n - t0,
    }
    c0 = max(0, t0 - 30)
    chart = [[_d(i), round(float(r["open"]), 2), round(float(r["high"]), 2), round(float(r["low"]), 2),
              round(float(r["close"]), 2), int(r["volume"]),
              None if pd.isna(r["sma"]) else round(float(r["sma"]), 2), int(r["stage"]),
              None if pd.isna(r["mrs"]) else round(float(r["mrs"]), 1)]
             for i, r in w.iloc[c0:].iterrows()]
    return {
        "symbol": symbol, "currency": cur, "generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "from": _d(w.index[t0]), "to": _d(w.index[-1]), "years": years,
        "now": strategy.snapshot(w), "summary": summary, "trades": trades, "events": events, "misses": misses,
        "open_position": open_pos, "pending": pending, "stops": stops, "chart": chart,
    }


def report(res: dict) -> str:
    """Resumen en texto, para el registro de la ejecución."""
    if res.get("error"):
        return f"=== {res['symbol']}: {res['error']}"
    s, cur = res["summary"], res["currency"]
    lines = [f"=== {res['symbol']} · {res['from']} → {res['to']} · ahora {strategy.STAGE_NAMES[res['now']['stage']]}",
             f"    {s['trades']} operaciones cerradas, {s['wins']} con ganancia · impacto en la cuenta "
             f"{s['account_pct']:+.2f} % · resultado encadenado "
             f"{s['compound_pct']:+.1f} % · comprar y mantener {s['buy_hold_pct']:+.1f} % · "
             f"invertido {s['weeks_invested']} de {s['weeks_total']} semanas"]
    for e in res["events"]:
        lines.append(f"    {e['date']}  {e['type']:<10} {e['text']}")
    for x in res["trades"]:
        lines.append(f"    OPERACIÓN {x['entry_date']} → {x['exit_date']}: {x['result_pct']:+.1f} % con el "
                     f"{x['invested_pct']:.1f} % de la cuenta = {x['account_pct']:+.2f} % de la cuenta ({x['exit_reason']})")
    if res["open_position"]:
        o = res["open_position"]
        lines.append(f"    POSICIÓN ABIERTA desde {o['entry_date']} a {_num(o['entry'])} {cur}, "
                     f"stop {_num(o['stop'])}, resultado {o['result_pct']:+.1f} %")
    for p in res["pending"]:
        lines.append(f"    ORDEN VIVA: {p}")
    return "\n".join(lines)


VARIANT_KEYS = ("summary", "trades", "events", "open_position", "pending", "stops")


def simulate_variants(symbol, daily, bench_daily, cfg, years, volumes, today=None) -> dict:
    """La misma repetición con distintas exigencias de volumen en la ruptura. La primera es la principal."""
    out = None
    for v in volumes:
        c = json.loads(json.dumps(cfg))
        c["entry"]["breakout_volume_mult"] = v
        res = simulate(symbol, daily, bench_daily, c, years, today)
        if res.get("error"):
            return res
        if out is None:
            out = dict(res)
            out["variants"], out["variant_order"] = {}, []
        key = f"{v:g}"
        out["variants"][key] = {k: res[k] for k in VARIANT_KEYS}
        out["variant_order"].append(key)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", required=True, help="tickers de Yahoo separados por espacios o comas")
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--volumes", default="", help="múltiplos de volumen a comparar; el primero es el principal")
    ap.add_argument("--set", dest="overrides", default="",
                    help="prueba sin publicar: reglas cambiadas, p. ej. entry.min_room=0")
    args = ap.parse_args(argv)
    cfg = config.load()
    overrides = [x for x in args.overrides.replace(",", " ").split() if "=" in x]
    for item in overrides:
        key, value = item.split("=", 1)
        section, name = key.split(".", 1)
        cfg[section][name] = type(cfg[section][name])(float(value))
        print(f"PRUEBA (no se publica): {key} = {cfg[section][name]}")
    tickers = [x.strip().upper() for x in args.tickers.replace(",", " ").split() if x.strip()]
    actual = cfg["entry"]["breakout_volume_mult"]
    volumes = [float(x) for x in args.volumes.replace(",", " ").split()] or [actual, 1.5, 1.2, 1.0, 0.0]
    benches = {x: cfg["benchmark"]["us" if currency(x) == "$" else "eu"] for x in tickers}
    raw = data.download_daily(sorted(set(tickers) | set(benches.values())), period=f"{args.years + 3}y")
    out_dir = config.ROOT / "docs" / "replay"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path = out_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {}
    for x in tickers:
        if x not in raw or benches[x] not in raw:
            print(f"=== {x}: sin datos en Yahoo (¿ticker correcto?)")
            continue
        try:
            res = simulate_variants(x, raw[x], raw[benches[x]], cfg, args.years, volumes)
        except Exception as exc:
            print(f"=== {x}: error en la simulación ({exc})")
            continue
        if res.get("error"):
            print(report(res))
            continue
        res["current_volume"] = f"{actual:g}"
        for key in res["variant_order"]:
            view = {**res, **res["variants"][key]}
            print(f"\n##### volumen exigido {key}×")
            print(report(view))
        if overrides:
            continue
        (out_dir / f"{x}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        index[x] = {"generated": res["generated"], "trades": res["summary"]["trades"],
                    "compound_pct": res["summary"]["compound_pct"]}
    if not overrides:
        index_path.write_text(json.dumps(dict(sorted(index.items())), ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
