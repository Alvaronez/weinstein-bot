"""Simulación de cartera a partir de las operaciones que guarda bot.backtest --dump.

    python -m bot.portfolio backtest/versiones.json --variant v1 --universe sp500 --positions 15

Cada operación viene simulada valor a valor con una cuenta de 100.000. Aquí se decide, semana a semana,
cuáles caben en la cartera (huecos, liquidez, riesgo total abierto) y se escalan al patrimonio de cada
momento. Límites: el universo es el índice de hoy (sesgo de supervivencia), la liquidez no renta nada y
una señal descartada no genera otra más tarde en el mismo valor.
"""
import argparse
import bisect
import json
import random

UNIT = 100_000.0


def _rank_key(rank: str, rng: random.Random):
    if rank == "azar":
        return lambda t: rng.random()
    if rank == "mrs":
        return lambda t: -(t.get("mrs") or 0)
    if rank == "stop_lejano":
        return lambda t: -(t.get("risk_pct") or 0)
    if rank == "volumen":
        return lambda t: -(t.get("vol_ratio") or 0)
    if rank == "pendiente":   # valores cuya media de 30 semanas sube con más fuerza
        return lambda t: -(t.get("slope_pct") or 0)
    if rank == "sobre_media":
        return lambda t: -(t.get("over_sma_pct") or 0)
    if rank == "clenow":   # momentum: pendiente anualizada de 26 semanas × R²
        return lambda t: -(t.get("mom_pct") or 0)
    if rank == "vcp":   # primero las rupturas que salen de la base más estrecha
        return lambda t: (t.get("tight5_pct") if t.get("tight5_pct") is not None else 999)
    if rank == "max52":   # primero las que rompen más arriba respecto al máximo de 52 semanas
        return lambda t: -(t.get("high52_pct") if t.get("high52_pct") is not None else -999)
    if rank == "cerca":   # órdenes anticipadas: primero las que tienen el precio más cerca del nivel de compra
        return lambda t: (t.get("dist_pct") if t.get("dist_pct") is not None else 999)
    if rank == "mrs_est":   # órdenes anticipadas: fuerza relativa que tendría el valor al ejecutarse la orden
        return lambda t: -(t.get("mrs_est") or 0)
    if rank == "mixto":   # fuerza relativa y distancia al stop, cada una normalizada de forma simple
        return lambda t: -((t.get("mrs") or 0) / 40 + (t.get("risk_pct") or 0) / 35)
    raise ValueError(rank)


def _victim(open_pos: list[dict], cand: dict, rule: dict) -> dict | None:
    """Posición que se vende para hacer hueco a `cand`, o None si ninguna cumple la regla de rotación.

    rule["by"]: "mrs" (menor fuerza relativa actual), "perf" (peor resultado desde la compra),
    "sma" (la más cerca o por debajo de su MM30). Filtros: min_weeks, only_flagged (ya tuvo venta parcial),
    max_mrs (su fuerza actual por debajo de ese valor), max_perf (resultado por debajo de ese %),
    margin (la fuerza de la señal nueva supera a la suya en al menos ese margen), min_cand (fuerza mínima de la nueva).
    """
    cm = cand.get("mrs") or 0.0
    if cm < rule.get("min_cand", -1e9):
        return None
    if "kinds" in rule and cand.get("kind") not in rule["kinds"]:
        return None
    pool = []
    for p in open_pos:
        if p["sh"] <= 0 or p.get("leave") or p["weeks"] < rule.get("min_weeks", 1):
            continue
        m = p["mark"]
        mrs = m[2] if len(m) > 2 and m[2] is not None else 0.0
        perf = (m[0] / p["avg"] - 1) * 100
        sma = m[4] if len(m) > 4 and m[4] is not None else 0.0
        if rule.get("only_flagged") and p["got"] <= 0:
            continue
        if "max_mrs" in rule and mrs >= rule["max_mrs"]:
            continue
        if "max_perf" in rule and perf >= rule["max_perf"]:
            continue
        if "margin" in rule and cm - mrs < rule["margin"]:
            continue
        if "max_sma" in rule and sma >= rule["max_sma"]:
            continue
        if "max_stage" in rule and not (len(m) > 3 and m[3] in rule["max_stage"]):
            continue
        risk0 = p["avg"] - p["t"]["init_stop"]
        keys = {"mrs": mrs, "perf": perf, "sma": sma,
                "r": (m[0] - p["avg"]) / risk0 if risk0 > 0 else 0.0,     # resultado en unidades de riesgo inicial
                "stop": m[0] / m[1] - 1 if m[1] else 0.0,                 # la más cerca de su stop
                "score": perf + mrs / 2,                                  # resultado y fuerza a la vez
                "pace": perf / max(p["weeks"], 1)}                        # resultado por semana en cartera
        pool.append((keys[rule.get("by", "mrs")], id(p), p))
    return min(pool)[2] if pool else None


def simulate(trades: list[dict], bench: list[list], *, positions: int = 15, risk_mult: float = 1.0,
             max_heat: float | None = None, rank: str = "mrs", pause_stops: int | None = None,
             pause_weeks: int = 2, max_weight: float = 0.10, cost: float = 0.0005,
             start: str | None = None, seed: int = 0, equity0: float = UNIT,
             weight: float | None = None, max_risk: float | None = None,
             idle_in_bench: float = 0.0, idle_rule: str = "siempre", trade_mult=None,
             skipped: list | None = None, rotate: dict | None = None, dyn: dict | None = None,
             group_cap: dict | None = None, order_cap: int | None = None) -> dict:
    """weight: si se indica, cada posición ocupa esa fracción del patrimonio (en vez de dimensionar por riesgo),
    recortada si hace falta para no arriesgar más de max_risk del patrimonio hasta el stop inicial."""
    rng = random.Random(seed)
    key = _rank_key(rank, rng)
    if start is None:   # diez años antes del último dato, como la simulación valor a valor
        y, rest = bench[-1][0][:4], bench[-1][0][4:]
        start = f"{int(y) - 10}{rest}"
    fridays = [d for d, _ in bench if d >= start]
    i0 = [d for d, _ in bench].index(fridays[0])
    fridays = [bench[i0 - 1][0]] + fridays if i0 > 0 else fridays
    bpx = dict(bench)

    # semana de decisión de cada operación: el último viernes anterior a su primera compra
    by_week: dict[str, list[dict]] = {}
    for t in trades:
        if t.get("ghost"):   # orden colocada que no llegó a ejecutarse: ocupa hueco esa semana y puede provocar una rotación
            j = bisect.bisect_right(fridays, t["week"]) - 1
        else:
            j = bisect.bisect_left(fridays, t["flows"][0][0]) - 1
        if j >= 0:
            by_week.setdefault(fridays[j], []).append(t)

    cash = equity0
    bench_units = 0.0   # liquidez aparcada en el índice (idle_in_bench: fracción de la liquidez libre)
    bdates = [d for d, _ in bench]
    bvals = [v for _, v in bench]

    def bench_ok(f):   # el índice por encima de su media de 30 semanas
        i = bdates.index(f)
        return idle_rule == "siempre" or (i >= 30 and bvals[i] > sum(bvals[i - 29:i + 1]) / 30)
    open_pos: list[dict] = []   # {"t": operación, "k": escala, "qty": títulos vivos, "fi": flujos procesados, "mark": (cierre, stop)}
    curve, invested, counts = [], [], []
    min_cash = 1.0   # liquidez mínima sobre el patrimonio: negativa = apalancamiento
    cut_n, cut_value, equity_prev = 0, 0.0, equity0
    rotations = wasted = 0
    peak, loss_weeks = equity0, []
    taken = skipped_slots = skipped_heat = skipped_cash = 0
    closed, pause_until = [], -1
    for wi, f in enumerate(fridays):
        stops_this_week = 0
        # 0. rotación con venta el lunes: se vende en la apertura, antes de cualquier compra de la semana
        for p in list(open_pos):
            if p.get("leave") == "open" and p["sh"] > 0:
                marks = p["t"]["marks"]
                nxt = marks[p["mi"]] if p["mi"] < len(marks) else None
                px = nxt[6] if nxt is not None and len(nxt) > 6 else p["mark"][0]
                proceeds = p["sh"] * px * (1 - cost - rotate.get("slip", 0.0025))
                cash += proceeds
                pnl = p["got"] + proceeds - p["cost"]
                closed.append({"symbol": p["t"]["symbol"], "entry": p["t"]["flows"][0][0], "exit": f,
                               "pnl": pnl, "pct_equity": pnl / p["eq_at_entry"] * 100, "rotated": True})
                open_pos.remove(p)
        # 1. flujos de la semana (prev, f]
        for p in list(open_pos):
            t = p["t"]
            while p["fi"] < len(t["flows"]) and t["flows"][p["fi"]][0] <= f:
                d, q, px = t["flows"][p["fi"]]
                p["fi"] += 1
                if q > 0:   # sin apalancamiento: se compra hasta donde llega la liquidez (y el índice aparcado)
                    funds = max(0.0, cash + bench_units * bpx[min(f, bdates[-1])])
                    sh = min(q * p["k"], funds / (px * (1 + cost)))
                    if p["sh"] > 0:   # ampliaciones: nunca por encima del peso máximo por valor
                        sh = max(0.0, min(sh, max_weight * equity_prev / px - p["sh"]))
                    if sh < q * p["k"] * 0.99:   # compra recortada por falta de liquidez
                        cut_n += 1
                        cut_value += (q * p["k"] - sh) * px / max(equity_prev, 1.0)
                else:       # las ventas reparten los títulos realmente comprados
                    sh = -p["sh"] * min(1.0, -q / p["qty"]) if p["qty"] > 0 else 0.0
                amount = sh * px
                cash -= amount + abs(amount) * cost
                if cash < 0 and bench_units > 0:   # se vende índice aparcado para pagar la compra
                    sell = min(bench_units, -cash / bpx[min(f, bdates[-1])])
                    bench_units -= sell
                    cash += sell * bpx[f]
                p["qty"] += q
                p["sh"] += sh
                if q > 0:
                    p["cost"] += amount
                    p["bq"] += q
                    p["bamt"] += q * px
                    p["avg"] = p["bamt"] / p["bq"]
                else:
                    p["got"] += -amount
            marks = t["marks"]
            while p["mi"] < len(marks) and marks[p["mi"]][0] <= f:
                p["mark"] = tuple(marks[p["mi"]][1:])   # cierre, stop y, si se volcaron, fuerza relativa, fase y % sobre la MM30
                p["weeks"] += 1
                p["mi"] += 1
            if p.get("leave") and p["sh"] > 0:   # rotación: venta del resto al cierre de la semana siguiente
                proceeds = p["sh"] * p["mark"][0] * (1 - cost - rotate.get("slip", 0.0025))
                cash += proceeds
                p["got"] += proceeds
                p["sh"], p["qty"], p["fi"] = 0.0, 0, len(t["flows"])
                p["rotated"] = True
            if p["qty"] <= 0 and p["fi"] >= len(t["flows"]):
                open_pos.remove(p)
                pnl = p["got"] - p["cost"]
                closed.append({"symbol": t["symbol"], "entry": t["flows"][0][0], "exit": t["flows"][-1][0],
                               "pnl": pnl, "pct_equity": pnl / p["eq_at_entry"] * 100})
                if pnl < 0:
                    stops_this_week += 1
                    loss_weeks.append(wi)
        # 2. valoración
        value = sum(p["sh"] * p["mark"][0] for p in open_pos)
        parked = bench_units * bpx[f]
        equity = cash + value + parked
        if idle_in_bench:   # se recoloca la liquidez libre cada semana
            target = max(0.0, cash + parked) * idle_in_bench if bench_ok(f) else 0.0
            cash += parked - target
            bench_units = target / bpx[f]
        curve.append((f, equity))
        equity_prev = equity
        invested.append(value / equity if equity > 0 else 0)
        min_cash = min(min_cash, cash / equity if equity > 0 else 0)
        counts.append(len(open_pos))
        if pause_stops and stops_this_week >= pause_stops:
            pause_until = wi + pause_weeks
        # 3. decisiones del fin de semana
        cands = sorted(by_week.get(f, []), key=key)
        heat = sum(p["sh"] * max(0.0, p["avg"] - p["mark"][1]) for p in open_pos) / equity
        slots = positions - sum(1 for p in open_pos if not p.get("leave"))
        reserved = 0.0
        rotated = 0
        # riesgo dinámico (solo pruebas): según la caída de la cuenta, lo invertido o las pérdidas recientes
        peak = max(peak, equity)
        dmult = 1.0
        if dyn:
            dd = (equity / peak - 1) * 100
            for thr, mult in dyn.get("dd", []):          # [(−10, 0.5)]: con la cuenta un 10 % bajo máximos, la mitad
                if dd <= thr:
                    dmult = mult
            inv_now = value / equity if equity > 0 else 0
            for thr, mult in dyn.get("cash", []):        # [(0.5, 2.0)]: con menos de la mitad invertida, el doble
                if inv_now < thr:
                    dmult *= mult
                    break
            if "streak" in dyn:                          # (n, semanas, multiplicador): n pérdidas cerradas en esas semanas
                n, weeks, mult = dyn["streak"]
                recent = sum(1 for wk in loss_weeks if wi - wk < weeks)
                if recent >= n:
                    dmult *= mult
        orders_left = None if order_cap is None else max(0, slots) + order_cap   # órdenes que se pueden colocar
        for t in cands:
            if orders_left is not None:
                if orders_left <= 0:
                    skipped_slots += 0 if t.get("ghost") else 1
                    continue
                orders_left -= 1
            if wi <= pause_until:
                skipped_slots += 1
                continue
            s0 = slots
            if group_cap and t.get("universe") in group_cap:   # tope de posiciones abiertas de un mismo grupo
                same = sum(1 for p in open_pos if p["t"].get("universe") == t["universe"] and not p.get("leave"))
                if same >= group_cap[t["universe"]]:
                    skipped_slots += 1
                    continue
            if slots <= 0 and rotate and rotated < rotate.get("max_week", 99):
                # rotación: se vende la posición más débil para hacer hueco a la señal nueva
                victim = _victim(open_pos, t, rotate)
                mode = rotate.get("when") or ("delay" if rotate.get("delay") else "now")
                if mode == "auto":   # con liquidez libre se compra primero y se vende al ejecutarse; si no, venta el lunes
                    need = (0.042 * equity if t.get("ghost")
                            else t["flows"][0][1] * t["flows"][0][2] * equity / UNIT * risk_mult * dmult)
                    if cash + bench_units * bpx[f] - reserved >= need:
                        mode = "delay"
                    else:
                        mode = "open" if t.get("kind") == "confirmación" else None
                if mode is None or (mode == "delay" and t.get("ghost")):
                    victim = None   # la compra no se ejecuta: no se vende nada
                if victim is not None and mode == "open":
                    victim["leave"] = "open"   # orden a mercado para la apertura del lunes
                    slots += 1
                    rotated += 1
                    rotations += 1
                    if t.get("ghost"):
                        wasted += 1
                elif victim is not None and mode == "delay":
                    victim["leave"] = True   # se vende durante la semana siguiente: el dinero aún no está disponible
                    if rotate.get("log") is not None:
                        rotate["log"].append({"week": f, "out": victim["t"], "into": t,
                                              "perf": (victim["mark"][0] / victim["avg"] - 1) * 100})
                    slots += 1
                    rotated += 1
                    rotations += 1
                elif victim is not None:
                    proceeds = victim["sh"] * victim["mark"][0] * (1 - cost - rotate.get("slip", 0.0025))
                    cash += proceeds
                    pnl = victim["got"] + proceeds - victim["cost"]
                    closed.append({"symbol": victim["t"]["symbol"], "entry": victim["t"]["flows"][0][0], "exit": f,
                                   "pnl": pnl, "pct_equity": pnl / victim["eq_at_entry"] * 100, "rotated": True})
                    open_pos.remove(victim)
                    slots += 1
                    rotated += 1
                    rotations += 1
            if t.get("ghost"):   # la orden se colocó y no se ejecutó: el hueco vuelve a estar libre la semana siguiente
                if s0 <= 0:
                    slots = s0   # el hueco abierto por la rotación queda reservado para esta orden toda la semana
                continue
            if slots <= 0:
                skipped_slots += 1
                if skipped is not None:   # señal que no cabe: cartera llena
                    skipped.append({"trade": t, "week": f, "held": [p["t"]["symbol"] for p in open_pos]})
                continue
            d, q, px = t["flows"][0]
            if weight:
                k = weight * equity / (q * px)
                if max_risk and px > t["init_stop"]:
                    k = min(k, max_risk * equity / (q * (px - t["init_stop"])))
            else:
                k = equity / UNIT * risk_mult * dmult
                if trade_mult:
                    k *= trade_mult(t)
                k = min(k, max_weight * equity / (q * px))
            new_heat = q * k * max(0.0, px - t["init_stop"]) / equity
            if max_heat is not None and heat + new_heat > max_heat:
                skipped_heat += 1
                continue
            avail = cash + bench_units * bpx[f] - reserved   # lo ya comprometido esta semana no se gasta dos veces
            if q * px * k > avail:
                k = avail / (q * px) * 0.98
                if q * px * k < 0.01 * equity:
                    skipped_cash += 1
                    continue
            reserved += q * px * k
            open_pos.append({"t": t, "k": k, "qty": 0, "sh": 0.0, "fi": 0, "mark": (px, t["init_stop"]), "avg": px,
                             "cost": 0.0, "got": 0.0, "eq_at_entry": equity, "bq": 0, "bamt": 0.0, "mi": 0, "weeks": 0})
            slots -= 1
            heat += new_heat
            taken += 1

    # ----- métricas
    eq = [e for _, e in curve]
    years = (len(eq) - 1) / 52.1775
    cagr = (eq[-1] / eq[0]) ** (1 / years) - 1
    peak, mdd = eq[0], 0.0
    for e in eq:
        peak = max(peak, e)
        mdd = min(mdd, e / peak - 1)
    b = [bpx[f] for f, _ in curve]
    bcagr = (b[-1] / b[0]) ** (1 / years) - 1
    bpeak, bmdd = b[0], 0.0
    for e in b:
        bpeak = max(bpeak, e)
        bmdd = min(bmdd, e / bpeak - 1)
    monthly, last = {}, {}
    for f, e in curve:
        monthly.setdefault(f[:7], e)
        last[f[:7]] = e
    months = sorted(last)
    mret = [last[m] / (last[months[i - 1]] if i else eq[0]) - 1 for i, m in enumerate(months)]
    yearly, ylast = {}, {}
    for f, e in curve:
        ylast[f[:4]] = e
    ys = sorted(ylast)
    for i, y in enumerate(ys):
        yearly[y] = round((ylast[y] / (ylast[ys[i - 1]] if i else eq[0]) - 1) * 100, 1)
    wins = [c for c in closed if c["pnl"] > 0]
    return {
        "cagr": round(cagr * 100, 2), "max_drawdown": round(mdd * 100, 1),
        "worst_month": round(min(mret) * 100, 1), "final": round(eq[-1]),
        "bench_cagr": round(bcagr * 100, 2), "bench_drawdown": round(bmdd * 100, 1),
        "alpha": round((cagr - bcagr) * 100, 2),
        "invested_avg": round(sum(invested) / len(invested) * 100), "positions_avg": round(sum(counts) / len(counts), 1),
        "rotations": rotations, "wasted_rotations": wasted, "cut_buys": cut_n, "cut_value_pct": round(cut_value * 100, 1),
        "min_cash_pct": round(min_cash * 100, 1), "invested_max": round(max(invested) * 100, 1),
        "taken": taken, "skipped_slots": skipped_slots, "skipped_heat": skipped_heat, "skipped_cash": skipped_cash,
        "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
        "avg_trade_pct_equity": round(sum(c["pct_equity"] for c in closed) / len(closed), 3) if closed else None,
        "worst_trade_pct_equity": round(min(c["pct_equity"] for c in closed), 2) if closed else None,
        "years": round(years, 1), "yearly": yearly, "curve": curve,
    }


def load(path: str, variant: str, universe: str | None = None) -> tuple[list[dict], list[list]]:
    d = json.load(open(path, encoding="utf-8"))
    ts = [t for t in d["trades"][variant] if t.get("flows") and (universe is None or t.get("universe") == universe)]
    return ts, d["bench"]


def averaged(trades, bench, seeds=20, **kw) -> dict:
    """Media de varias ejecuciones con elección al azar: referencia para juzgar un criterio de elección."""
    runs = [simulate(trades, bench, rank="azar", seed=s, **kw) for s in range(seeds)]
    out = {k: round(sum(r[k] for r in runs) / seeds, 2) for k in ("cagr", "max_drawdown", "worst_month", "invested_avg")}
    out["cagr_min"], out["cagr_max"] = min(r["cagr"] for r in runs), max(r["cagr"] for r in runs)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--variant", required=True)
    ap.add_argument("--universe", default=None)
    ap.add_argument("--positions", type=int, default=15)
    ap.add_argument("--risk-mult", type=float, default=1.0)
    ap.add_argument("--max-heat", type=float, default=None)
    ap.add_argument("--rank", default="mrs")
    args = ap.parse_args(argv)
    trades, bench = load(args.file, args.variant, args.universe)
    r = simulate(trades, bench, positions=args.positions, risk_mult=args.risk_mult, max_heat=args.max_heat,
                 rank=args.rank)
    r.pop("curve")
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
