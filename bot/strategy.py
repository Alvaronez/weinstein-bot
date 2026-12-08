"""Reglas de Weinstein: entradas, tamaño, stops, reducciones y salidas.

Funciones puras: reciben velas semanales ya analizadas y devuelven decisiones.
No conocen el bróker.
"""
import math

import numpy as np
import pandas as pd

from .indicators import add_indicators
from .resistance import origin_low, swing_lows, zones_above
from .stages import classify

STAGE_NAMES = {0: "sin datos", 1: "Fase 1", 2: "Fase 2", 3: "Fase 3", 4: "Fase 4"}


def analyze(w: pd.DataFrame, bench_close: pd.Series, cfg: dict) -> pd.DataFrame:
    return classify(add_indicators(w, bench_close, cfg), cfg)


def snapshot(w: pd.DataFrame) -> dict:
    r = w.iloc[-1]

    def num(x, nd=2):
        return None if pd.isna(x) else round(float(x), nd)

    return {
        "stage": int(r["stage"]),
        "trend_age": int(r["trend_age"]),
        "close": num(r["close"]),
        "sma": num(r["sma"]),
        "slope_pct": num(r["slope"] * 100),
        "mrs": num(r["mrs"]),
        "vol_ratio": num(r["vol_ratio"]),
    }


def money(x: float) -> str:
    """12345.6 → '12.345,60 $'. Alpaca solo opera EE. UU.: las órdenes van en dólares."""
    return f"{x:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + " $"


def describe(w: pd.DataFrame, decision: dict, prev_stop: float | None, cfg: dict, today: str) -> str:
    """Breve análisis de una posición abierta para la web (R-W5).

    Tres frases: cómo está el valor, qué se ha hecho esta semana (aunque sea nada)
    y qué se está vigilando.
    """
    r = w.iloc[-1]
    stage, flags = int(r["stage"]), decision["flags"]
    thr = cfg["stages"]["flat_threshold"]
    gap = (r["close"] / r["sma"] - 1) * 100
    ma = "sigue subiendo" if r["slope"] > thr else "está cayendo" if r["slope"] < -thr else "se ha aplanado"
    lado = "por encima" if gap >= 0 else "por debajo"
    rs_ok = not pd.isna(r["mrs"]) and r["mrs"] > 0
    rs = "se comporta mejor que el S&P 500" if rs_ok else "se comporta peor que el S&P 500"
    estado = {2: "Sigue en Fase 2, en tendencia alcista", 3: "Ha entrado en Fase 3 y la tendencia se agota",
              4: "Ha entrado en Fase 4, en tendencia bajista", 1: "Está en Fase 1, formando suelo"}[stage]
    situacion = f"{estado}: cotiza un {abs(gap):.0f} % {lado} de su media de 30 semanas, que {ma}, y {rs}."

    stop = decision["stop"]
    if decision["action"] == "exit":
        hecho = "Se vende toda la posición en la próxima apertura."
    elif decision["action"] == "reduce":
        hecho = f"Esta semana se vende el {decision["fraction"] * 100:.0f} % de la posición y el stop queda en {money(stop)}."
    elif prev_stop is not None and stop != prev_stop:
        hecho = f"Esta semana se ha subido el stop de {money(prev_stop)} a {money(stop)} tras la última corrección."
    else:
        hecho = f"Esta semana no ha dado ninguna señal: no hay que mover nada y el stop sigue en {money(stop)}."

    if decision["action"] == "exit":
        vigila = ""
    elif stage == 3:
        vigila = "Se vigila de cerca: si pasa a Fase 4 se venderá el resto."
    elif not rs_ok and "rs" not in flags:
        vigila = "Se vigila su fuerza relativa: si sigue negativa otra semana se reducirá la posición."
    else:
        vigila = "Se sigue vigilando que mantenga la media de 30 semanas y su fuerza frente al índice."

    fecha = "/".join(reversed(today.split("-")))
    return " ".join(x for x in (situacion, hecho, vigila, f"Revisada el {fecha}.") if x)


def round_price(p: float) -> float:
    return round(p, 2) if p >= 1 else round(p, 4)


# ---------------------------------------------------------------- entradas

def find_breakout(w: pd.DataFrame, cfg: dict) -> dict | None:
    """Ruptura más reciente de una resistencia válida (R-E2).

    Recorre las últimas semanas y, para cada una, reconstruye las resistencias tal
    como estaban la semana anterior. Hay ruptura si el cierre las supera.
    """
    e, rc = cfg["entry"], cfg["resistance"]
    closes = w["close"].values
    n = len(w)
    first = None
    for back in range(e["breakout_window_weeks"]):
        b = n - 1 - back
        prior = w.iloc[:b]
        if len(prior) < cfg["stages"]["ma_weeks"]:
            break
        broken = [z for z in zones_above(prior, cfg)
                  if (z["touches"] >= 2 or z["age"] >= rc["min_base_weeks"])
                  and closes[b] > z["level"] * (1 + e["trigger_buffer"])]
        if broken:
            z = max(broken, key=lambda z: z["level"])
            bo = {"index": b, "weeks_ago": back, "level": z["level"], "touches": z["touches"],
                  "base_weeks": max(z["age"], rc["min_base_weeks"]),
                  "vol_ratio": float(w["vol_ratio"].iloc[b]),
                  "mrs": float(w["mrs"].iloc[b])}
            if not e.get("skip_weak_breakouts"):
                return bo
            # una ruptura posterior sin volumen no tapa a una anterior que sí lo tuvo y sigue vigente
            if first is None:
                first = bo
            if not pd.isna(bo["vol_ratio"]) and bo["vol_ratio"] >= e["breakout_volume_mult"]:
                return bo
    return first


def check_entry(w: pd.DataFrame, cfg: dict) -> tuple[dict | None, str, bool]:
    """Devuelve (setup, motivo, hubo_ruptura).

    setup es None si no procede colocar órdenes; motivo lo explica (R-E8).
    Un setup lleva una o dos órdenes: compra tras la confirmación y compra en el retroceso.
    """
    e = cfg["entry"]
    r = w.iloc[-1]
    close, sma, stage = float(r["close"]), float(r["sma"]), int(r["stage"])

    # R-E1 · Fase 2, o salida de la base con la MM30 ya girando
    starting = stage == 1 and close > sma and r["slope"] >= 0
    if stage != 2 and not starting:
        return None, f"no está en Fase 2 ({STAGE_NAMES[stage]})", False
    min_mrs = e.get("min_mrs", 0)
    if pd.isna(r["mrs"]) or r["mrs"] <= min_mrs:
        return None, ("fuerza relativa de Mansfield negativa" if not min_mrs
                      else f"fuerza relativa de Mansfield por debajo de {min_mrs}"), False
    if close < e["min_price"]:
        return None, "precio por debajo del mínimo", False

    # R-E2 · ruptura reciente y confirmada por volumen
    bo = find_breakout(w, cfg)
    if bo is None:
        return None, f"sin ruptura de resistencia en las últimas {e['breakout_window_weeks']} semanas", False
    level, ago = bo["level"], bo["weeks_ago"]
    cuando = "esta semana" if ago == 0 else f"hace {ago} sem."
    if pd.isna(bo["vol_ratio"]) or bo["vol_ratio"] < e["breakout_volume_mult"]:
        return None, (f"ruptura de {level:.2f} {cuando} sin volumen suficiente "
                      f"({bo['vol_ratio']:.1f}× la media, se exige {e['breakout_volume_mult']}×)"), True
    if (w["close"].iloc[bo["index"]:] < level * (1 - e["fail_tolerance"])).any():
        return None, f"ruptura de {level:.2f} fallida: el precio volvió a perder el nivel", True

    # R-S1 · stop siempre bajo la MM30 y bajo el pivote del que arrancó la subida
    pivot = origin_low(w, cfg["stops"]["swing_window"], bo["index"])
    stop = round_price(min(pivot, sma) * (1 - cfg["stops"]["buffer"]))
    # SOLO PARA PRUEBAS · tope de distancia al stop: "tope" acerca el stop; "filtro" descarta la señal
    if e.get("max_risk"):
        ref = close * (1 + e["confirm_buffer"]) if ago == 0 else level * (1 + e["pullback_buffer"])
        if e.get("max_risk_mode") == "filtro":
            if (ref - stop) / ref > e["max_risk"]:
                return None, f"stop a más de un {e['max_risk']:.0%} de la compra", True
        else:
            stop = max(stop, round_price(ref * (1 - e["max_risk"])))

    # R-E3 · dos compras posibles
    orders, notes = [], []
    if ago == 0:   # sin tope de distancia al nivel roto: el tamaño se ajusta al riesgo (R-E5)
        orders.append({"kind": "confirmación", "limit": round_price(close * (1 + e["confirm_buffer"]))})
        if close > level * 1.07:
            notes.append(f"cierre un {close / level - 1:.0%} sobre el nivel roto")
    orders.append({"kind": "retroceso", "limit": round_price(level * (1 + e["pullback_buffer"]))})
    if e.get("full_first"):   # una sola compra con el tamaño completo
        orders = orders[:1]

    # R-E4 · la siguiente resistencia debe dejar al menos un 12 % de margen sobre la compra
    top = max(o["limit"] for o in orders)
    above = [z["level"] for z in zones_above(w, cfg)
             if z["confirmed"] and z["age"] > ago and z["level"] > top]
    next_res = min(above) if above else None

    kept, why = [], ""
    for o in orders:
        risk = o["limit"] - stop
        if risk <= 0:
            why = "el stop quedaría por encima del precio de compra"
            continue
        if next_res is not None:
            room = next_res / o["limit"] - 1
            if room < e["min_room"]:
                why = (f"resistencia superior en {next_res:.2f}: a un {room:.0%} de la compra "
                       f"(mínimo {e['min_room']:.0%})")
                continue
        kept.append(o)
    if not kept:
        return None, why, True

    # atributos de la semana de la ruptura (para informes y pruebas)
    base = w.iloc[:len(w) - ago]
    tight5 = (round((float(base["high"].iloc[-6:-1].max()) / float(base["low"].iloc[-6:-1].min()) - 1) * 100, 1)
              if len(base) > 6 else None)
    high52 = (round((float(base["close"].iloc[-1]) / float(base["high"].iloc[-53:-1].max()) - 1) * 100, 1)
              if len(base) > 30 else None)
    mom = None
    if len(base) >= 26:   # momentum tipo Clenow: pendiente anualizada de la regresión exponencial × R²
        y = np.log(base["close"].iloc[-26:].to_numpy(dtype=float))
        x = np.arange(len(y))
        slope, icpt = np.polyfit(x, y, 1)
        ss = float(((y - y.mean()) ** 2).sum())
        r2 = 1 - float(((y - (slope * x + icpt)) ** 2).sum()) / ss if ss > 0 else 0.0
        mom = round((math.exp(slope * 52) - 1) * 100 * r2, 1)
    # filtros SOLO PARA PRUEBAS: contracción previa y cercanía al máximo de 52 semanas
    if e.get("max_tight5") and (tight5 is None or tight5 > e["max_tight5"]):
        return None, f"base poco estrecha antes de la ruptura ({tight5} % en 5 semanas)", True
    if e.get("min_high52") is not None and (high52 is None or high52 < e["min_high52"]):
        return None, f"ruptura lejos del máximo de 52 semanas ({high52} %)", True

    room_pct = None if next_res is None else round((next_res / kept[0]["limit"] - 1) * 100, 1)
    libre = ("subida libre" if next_res is None
             else f"siguiente resistencia {next_res:.2f} (a un {room_pct:.0f} %)")
    risk_pct = (kept[0]["limit"] - stop) / kept[0]["limit"] * 100
    reason = (f"{STAGE_NAMES[stage]}; rompió {level:.2f} ({bo['touches']} toques) {cuando} con "
              f"{bo['vol_ratio']:.1f}× de volumen; MRS {r['mrs']:+.1f}; {libre}; "
              f"stop a un {risk_pct:.0f} % (pivote {pivot:.2f}, MM30 {sma:.2f})")
    if notes:
        reason += "; " + "; ".join(notes)
    return {
        "orders": kept, "entry": kept[0]["limit"], "stop": stop,
        "zone": round_price(level), "weeks_ago": ago, "risk_pct": round(risk_pct, 1),
        "pivot": round_price(pivot),
        "vol_ratio": round(bo["vol_ratio"], 1), "mrs": round(float(r["mrs"]), 1),
        "next_resistance": None if next_res is None else round_price(next_res),
        "room_pct": room_pct,   # margen hasta la siguiente resistencia; None = subida libre
        "atr": None if pd.isna(r.get("atr")) else round(float(r["atr"]), 4),   # rango medio semanal (R-E5f)
        "extra": {"stage": stage, "trend_age": int(r["trend_age"]), "touches": bo["touches"],
                  "base_weeks": bo["base_weeks"], "over_level_pct": round((close / level - 1) * 100, 1),
                  "over_sma_pct": round((close / sma - 1) * 100, 1), "slope_pct": round(float(r["slope"]) * 100, 2),
                  "atr_pct": None if pd.isna(r.get("atr")) else round(float(r["atr"]) / close * 100, 1),
                  "tight5_pct": tight5, "high52_pct": high52, "mom_pct": mom,
                  "kind": kept[0]["kind"]},
        "reason": reason,
    }, reason, True


def pre_breakout(w: pd.DataFrame, cfg: dict, strict) -> dict | None:
    """SOLO PARA PRUEBAS. Orden de compra anticipada: stop de compra justo sobre una resistencia.

    strict=True exige ya Fase 2 (o salida de base) y fuerza relativa positiva antes de la ruptura;
    strict=False solo exige precio sobre la MM30 y deja el resto para la revisión del fin de semana;
    strict="nivel" exige precio sobre la MM30 y que el precio de la orden, de ejecutarse, deje la fuerza
    relativa de Mansfield por encima de cero (aunque hoy sea negativa): se elige la resistencia más cercana
    que lo cumple.
    """
    e, rc = cfg["entry"], cfg["resistance"]
    r = w.iloc[-1]
    close, sma = float(r["close"]), float(r["sma"])
    if pd.isna(r["sma"]) or close < e["min_price"] or close <= sma:
        return None
    if strict is True:
        stage = int(r["stage"])
        starting = stage == 1 and r["slope"] >= 0
        if (stage != 2 and not starting) or pd.isna(r["mrs"]) or r["mrs"] <= 0:
            return None
    zones = zones_above(w, cfg)
    valid = [z for z in zones if z["touches"] >= 2 or z["age"] >= rc["min_base_weeks"]]
    mrs_at = lambda price: None if pd.isna(r["mrs"]) else (price / close * (1 + float(r["mrs"]) / 100) - 1) * 100
    if strict == "nivel":   # con el índice quieto, la fuerza relativa sube en la misma proporción que el precio
        valid = [z for z in valid if (mrs_at(z["level"] * (1 + e["trigger_buffer"])) or -1) > 0]
    if not valid:
        return None
    z = valid[0]
    trigger = round_price(z["level"] * (1 + e["trigger_buffer"]))
    above = [x["level"] for x in zones if x["confirmed"] and x["level"] > z["level"]]
    next_res = min(above) if above else None
    if next_res is not None and next_res / trigger - 1 < e["min_room"]:
        return None
    pivot = origin_low(w, cfg["stops"]["swing_window"], len(w) - 1)
    stop = round_price(min(pivot, sma) * (1 - cfg["stops"]["buffer"]))
    if stop >= trigger:
        return None
    est = mrs_at(trigger)
    return {"level": z["level"], "trigger": trigger, "stop": stop,
            "room_pct": None if next_res is None else round((next_res / trigger - 1) * 100, 1),
            "risk_pct": round((trigger - stop) / trigger * 100, 1),
            "mrs_est": None if est is None else round(est, 1), "dist_pct": round((trigger / close - 1) * 100, 1),
            "mrs_now": None if pd.isna(r["mrs"]) else round(float(r["mrs"]), 1), "stage": int(r["stage"])}


def double_top(w: pd.DataFrame, cfg: dict, rs_rule: bool = True) -> dict | None:
    """SOLO PARA PRUEBAS. Orden de compra sobre el máximo de una ruptura fallida de la MM30 (doble techo).

    Patrón: el precio cierra sobre la MM30, marca un máximo y vuelve a cerrar por debajo de la media (ruptura
    fallida). Desde ese cierre se coloca un stop de compra sobre aquel máximo, mientras no se haya superado.
    Con rs_rule, la fuerza relativa no llegó a ser positiva durante la ruptura fallida y el precio de la orden,
    de ejecutarse, la deja por encima de cero.
    """
    e = cfg["entry"]
    n = len(w)
    c, s, h, m = w["close"].values, w["sma"].values, w["high"].values, w["mrs"].values
    t = n - 1
    close, sma = float(c[t]), float(s[t])
    if np.isnan(sma) or close < e["min_price"]:
        return None
    max_age = e.get("double_max_age", 52)
    f = None   # semana más reciente que cierra bajo la media tras haber cerrado por encima
    for i in range(t, max(t - max_age, 1), -1):
        if np.isnan(s[i - 1]):
            break
        if c[i] < s[i] and c[i - 1] > s[i - 1]:
            f = i
            break
    if f is None:
        return None
    a = f - 1   # primera semana de la racha sobre la media
    while a - 1 >= 0 and not np.isnan(s[a - 1]) and c[a - 1] > s[a - 1]:
        a -= 1
    if a == 0 or np.isnan(s[a - 1]):
        return None
    peak = a + int(np.argmax(h[a:f + 1]))
    level = float(h[peak])
    if t - peak > max_age or level <= close or (f < t and float(h[f + 1:].max()) >= level):
        return None
    rs_run = m[a:f]
    rs_max = None if np.isnan(rs_run).any() else float(rs_run.max())
    if rs_rule and (rs_max is None or rs_max > 0):
        return None
    trigger = round_price(level * (1 + e["trigger_buffer"]))
    if trigger <= sma:
        return None
    est = None if np.isnan(m[t]) else (trigger / close * (1 + float(m[t]) / 100) - 1) * 100
    if rs_rule and (est is None or est <= 0):
        return None
    above = [x["level"] for x in zones_above(w, cfg) if x["confirmed"] and x["level"] > level * 1.001]
    next_res = min(above) if above else None
    if next_res is not None and next_res / trigger - 1 < e["min_room"]:
        return None
    pivot = origin_low(w, cfg["stops"]["swing_window"], t)
    stop = round_price(min(pivot, sma) * (1 - cfg["stops"]["buffer"]))
    if stop >= trigger:
        return None
    return {"level": level, "trigger": trigger, "stop": stop,
            "room_pct": None if next_res is None else round((next_res / trigger - 1) * 100, 1),
            "risk_pct": round((trigger - stop) / trigger * 100, 1),
            "mrs_est": None if est is None else round(est, 1), "dist_pct": round((trigger / close - 1) * 100, 1),
            "mrs_now": None if np.isnan(m[t]) else round(float(m[t]), 1), "stage": int(w["stage"].iloc[-1]),
            "run_weeks": f - a, "age": t - peak, "since_fail": t - f,
            "rs_max": None if rs_max is None else round(rs_max, 1), "over_sma": bool(close > sma)}


def confirmation(w: pd.DataFrame, cfg: dict, level: float, full) -> tuple[bool, str]:
    """SOLO PARA PRUEBAS. Revisión del fin de semana de una compra anticipada.

    full=False: basta el cierre sobre la resistencia; "fuerza": además fuerza relativa positiva;
    True: además Fase 2 y volumen.
    """
    e = cfg["entry"]
    r = w.iloc[-1]
    close, stage = float(r["close"]), int(r["stage"])
    if close <= level * (1 + e["trigger_buffer"]):
        return False, "el cierre semanal no superó la resistencia"
    if not full:
        return True, ""
    if pd.isna(r["mrs"]) or r["mrs"] <= 0:
        return False, "fuerza relativa negativa"
    if full == "fuerza":
        return True, ""
    if stage != 2 and not (stage == 1 and close > r["sma"] and r["slope"] >= 0):
        return False, f"no está en Fase 2 ({STAGE_NAMES[stage]})"
    if pd.isna(r["vol_ratio"]) or r["vol_ratio"] < e["breakout_volume_mult"]:
        return False, f"volumen insuficiente ({r['vol_ratio']:.1f}×)"
    return True, ""


def risk_multiplier(mrs: float | None, cfg: dict) -> float:
    """R-E5e: más riesgo a las señales con más fuerza relativa y menos a las más débiles."""
    s = cfg["risk"].get("strength")
    if not s or mrs is None:
        return 1.0
    if mrs >= s["strong_mrs"]:
        return s["strong_mult"]
    if mrs < s["weak_mrs"]:
        return s["weak_mult"]
    return 1.0


def position_size(equity: float, entry: float, stop: float, cfg: dict, market_stage: int,
                  mrs: float | None = None) -> int:
    """R-E5 y R-E4: tamaño por riesgo, limitado por peso máximo."""
    risk_pct = cfg["risk"]["risk_per_trade"] * (0.5 if market_stage == 3 else 1.0) * risk_multiplier(mrs, cfg)
    by_risk = equity * risk_pct / (entry - stop)
    by_weight = equity * cfg["risk"]["max_position_pct"] / entry
    return max(0, math.floor(min(by_risk, by_weight)))


# ------------------------------------------------- gestión de la posición

def manage(w: pd.DataFrame, pos: dict, cfg: dict) -> dict:
    """Decide qué hacer con una posición abierta.

    pos: {'stop': float|None, 'entry_date': 'YYYY-MM-DD', 'flags': [..]}
    Devuelve {'action': 'hold'|'reduce'|'exit', 'fraction', 'stop', 'reasons', 'flags'}.
    """
    wk, st = cfg["weakness"], cfg["stops"]
    r = w.iloc[-1]
    close, sma, stage = float(r["close"]), float(r["sma"]), int(r["stage"])
    flags = list(pos.get("flags", []))
    cur_stop = pos.get("stop")
    entry_date = pd.Timestamp(pos["entry_date"])

    # R-D5 · Fase 4: fuera
    if stage == 4 and wk.get("stage4_exit", True):   # stage4_exit = False solo en pruebas
        return {"action": "exit", "fraction": 1.0, "stop": cur_stop, "flags": flags,
                "reasons": ["Fase 4: cierre bajo la MM30 descendente"]}

    # Salidas adicionales (desactivadas si valen 0): ruptura fallida y posición que no avanza
    ex = cfg.get("exits") or {}
    held = int((w.index >= entry_date).sum())   # semanas en cartera, contando la de la compra
    if ex.get("fail_weeks") and pos.get("zone") and held <= ex["fail_weeks"] \
            and close < pos["zone"] * (1 - ex.get("fail_tolerance", 0.0)):
        return {"action": "exit", "fraction": 1.0, "stop": cur_stop, "flags": flags,
                "reasons": [f"ruptura fallida: cierre semanal por debajo del nivel roto ({pos['zone']:.2f})"]}
    if ex.get("time_weeks") and pos.get("entry_price") and held == ex["time_weeks"] \
            and close < pos["entry_price"] * (1 + ex.get("time_min_gain", 0.0)):
        return {"action": "exit", "fraction": 1.0, "stop": cur_stop, "flags": flags,
                "reasons": [f"sin avance tras {held} semanas"]}

    # R-D1..R-D4 · reducciones, cada una una sola vez
    fraction, reasons = 0.0, []
    # stage3_below_ma (solo pruebas): la Fase 3 solo cuenta si el precio ha perdido la media
    if stage == 3 and "stage3" not in flags and (not wk.get("stage3_below_ma") or close < sma):
        flags.append("stage3")
        part, extra = wk["stage3_reduce"], ""
        mode = wk.get("stage3_variable")   # solo pruebas: "completa" o "solo_mas"
        if mode and pos.get("entry_price"):
            since = w["close"][w.index >= entry_date - pd.Timedelta(days=6)]
            gain = close / pos["entry_price"] - 1
            from_high = close / float(since.max()) - 1 if len(since) else 0.0
            week = close / float(w["close"].iloc[-2]) - 1
            if gain >= 0.40 or from_high <= -0.20 or week <= -0.08:
                part, extra = 1.0, " con daño fuerte o tras una gran subida: se vende todo"
            elif mode == "completa" and close > sma and 0 <= r["slope"] < 0.005:
                part, extra = 0.25, " solo porque la media se aplana, con el precio por encima: se vende menos"
        fraction = max(fraction, part)
        reasons.append("entra en Fase 3 (la MM30 se aplana o el precio la pierde)" + extra)
    n = wk["rs_negative_weeks"]
    if "rs" not in flags and len(w) >= n and (w["mrs"].iloc[-n:] < 0).all():
        flags.append("rs")
        fraction = max(fraction, wk["rs_negative_reduce"])
        reasons.append(f"MRS negativa {n} semanas seguidas")

    # Debilidad por RSI semanal (weakness.rsi_mode; vacío = desactivada)
    mode = wk.get("rsi_mode")
    if mode and "rsi" in w and not pd.isna(w["rsi"].iloc[-1]):
        rsi = w["rsi"]
        cur = float(rsi.iloc[-1])
        since = rsi[w.index >= entry_date]
        hit = None
        if mode == "salida40" and cur < 40:
            return {"action": "exit", "fraction": 1.0, "stop": cur_stop, "flags": flags,
                    "reasons": [f"RSI semanal en {cur:.0f}, por debajo de 40"]}
        if mode == "bajo50" and cur < 50:
            hit = f"RSI semanal en {cur:.0f}, por debajo de 50"
        elif mode == "sobrecompra" and since.max() >= 70 and cur < 60:
            hit = f"RSI semanal en {cur:.0f} tras haber superado 70"
        elif mode == "divergencia" and len(w) > 27 and close >= w["close"].iloc[-26:].max() \
                and cur < float(rsi.iloc[-27:-1].max()) - 10:
            hit = f"divergencia bajista: nuevo máximo con RSI en {cur:.0f}"
        if hit and "rsi" not in flags:
            flags.append("rsi")
            fraction = max(fraction, wk.get("rsi_reduce", 0.5))
            reasons.append(hit)

    # R-S3, R-S4 · stop de seguimiento, nunca baja
    lows = [p for d, p in swing_lows(w, st["swing_window"])
            if cur_stop is None or d >= entry_date]
    trail = st.get("trail_buffer", st["buffer"])   # trail_buffer solo se usa en pruebas
    candidate = None
    if lows:
        ref = lows[-1] if stage == 3 else min(lows[-1], sma)
        candidate = ref * (1 - trail)
    elif cur_stop is None:
        candidate = sma * (1 - st["buffer"])
    new_stop = cur_stop
    # Refuerzo de las primeras semanas (solo pruebas): stop al precio de compra y stop ATR
    entry = pos.get("entry_price")
    risk0 = entry - pos["init_stop"] if entry and pos.get("init_stop") else None
    be = st.get("breakeven")
    if be and entry:
        trigger = (entry if be == "cierre" else entry * (1 + st.get("breakeven_pct", 0.05)) if be == "pct"
                   else entry + risk0 if risk0 else None)
        if trigger is not None and close > trigger:
            candidate = max(candidate or 0.0, entry)
    if st.get("chandelier_atr") and "atr" in w and not pd.isna(r["atr"]):
        since = w["close"][w.index >= entry_date - pd.Timedelta(days=6)]
        if len(since):
            candidate = max(candidate or 0.0, float(since.max()) - st["chandelier_atr"] * float(r["atr"]))
    if st.get("scale_out_r") and risk0 and "tp" not in flags and close >= entry + st["scale_out_r"] * risk0:
        flags.append("tp")
        fraction = max(fraction, st.get("scale_out_frac", 0.33))
        reasons.append(f"ganancia de {st['scale_out_r']:g} veces el riesgo inicial: venta parcial")
        candidate = max(candidate or 0.0, entry)
    if candidate is not None and candidate < close and (cur_stop is None or candidate > cur_stop):
        new_stop = round_price(candidate)
        if cur_stop is not None:
            reasons.append(f"stop subido de {cur_stop:.2f} a {new_stop:.2f}")
    if st.get("fixed") and cur_stop is not None:   # solo pruebas: el stop no se mueve
        new_stop = cur_stop
    if new_stop is None:  # sin referencia válida por debajo del precio
        new_stop = round_price(close * (1 - st["fallback_pct"]))

    return {"action": "reduce" if fraction > 0 else "hold", "fraction": fraction,
            "stop": new_stop, "flags": flags, "reasons": reasons or ["sin cambios"]}
