"""Prueba amplia de las reglas de compra sobre un índice entero.

    python -m bot.backtest --years 10 --volumes "2 1.5 1.2 1 0"

Repite la simulación de bot.replay valor a valor (cada uno con su propia cuenta de 100.000) y agrega
las operaciones. Mide la calidad de las señales, no la rentabilidad de una cartera: no hay límite de
posiciones ni de liquidez, y el universo es el índice de hoy (sesgo de supervivencia).
"""
import argparse
import csv
import json
import statistics
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

from . import config, data, replay, universe

QUICK_FAIL_WEEKS = 8   # pérdida cerrada en 8 semanas o menos: ruptura falsa
VOL_BUCKETS = [(0, 1, "menos de 1×"), (1, 1.2, "1× a 1,2×"), (1.2, 1.5, "1,2× a 1,5×"),
               (1.5, 2, "1,5× a 2×"), (2, 3, "2× a 3×"), (3, 1e9, "3× o más")]
ROOM_BUCKETS = [(12, 25, "12 a 25 %"), (25, 50, "25 a 50 %"), (50, 1e9, "más de 50 %")]
RISK_BUCKETS = [(0, 10, "stop a menos del 10 %"), (10, 20, "10 a 20 %"), (20, 35, "20 a 35 %"),
                (35, 1e9, "más del 35 %")]


def aggregate(trades: list[dict]) -> dict:
    """Estadística de un conjunto de operaciones cerradas."""
    n = len(trades)
    if not n:
        return {"trades": 0}
    res = [t["result_pct"] for t in trades]
    wins = [x for x in res if x > 0]
    losses = [x for x in res if x <= 0]
    rs = [t["r_multiple"] for t in trades if t.get("r_multiple") is not None]
    acct = [t["account_pct"] for t in trades]
    quick = [t for t in trades if t["result_pct"] <= 0 and t["weeks"] <= QUICK_FAIL_WEEKS]
    return {
        "trades": n,
        "win_rate": round(len(wins) / n * 100, 1),
        "avg_win_pct": round(sum(wins) / len(wins), 1) if wins else None,
        "avg_loss_pct": round(sum(losses) / len(losses), 1) if losses else None,
        "avg_result_pct": round(sum(res) / n, 2),
        "median_result_pct": round(statistics.median(res), 1),
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None,
        "account_per_trade": round(sum(acct) / n, 3),
        "account_sum": round(sum(acct), 1),
        "quick_fail_pct": round(len(quick) / n * 100, 1),
        "big_winners": sum(1 for x in res if x >= 50),
        "avg_weeks": round(sum(t["weeks"] for t in trades) / n, 1),
    }


def concurrency(trades: list[dict]) -> dict:
    """Cuántas posiciones habrían estado abiertas a la vez."""
    if not trades:
        return {"avg": 0, "max": 0}
    start = min(t["entry_date"] for t in trades)
    end = max(t["exit_date"] for t in trades)
    weeks = pd.date_range(start, end, freq="W-FRI")
    counts = pd.Series(0, index=weeks)
    for t in trades:
        counts.loc[t["entry_date"]:t["exit_date"]] += 1
    return {"avg": round(float(counts.mean()), 1), "max": int(counts.max()),
            "weeks_over_15": round(float((counts > 15).mean()) * 100, 1)}


def buckets(trades: list[dict], field: str, ranges: list[tuple], none_label: str | None = None) -> list[dict]:
    out = []
    if none_label:
        out.append({"label": none_label, **aggregate([t for t in trades if t.get(field) is None])})
    for lo, hi, label in ranges:
        out.append({"label": label, **aggregate([t for t in trades
                                                 if t.get(field) is not None and lo <= t[field] < hi])})
    return out


# Experimentos con nombre: cada variante cambia claves "sección.clave" de la configuración
FUERZA = {"weak_mrs": 10, "weak_mult": 0.6, "strong_mrs": 25, "strong_mult": 1.5}

TOPE8 = {"entry.max_risk": 0.08, "entry.max_risk_mode": "tope"}
SIN_RED = {"weakness.stage3_reduce": 0.0, "weakness.rs_negative_reduce": 0.0}
EXPERIMENTS = {
    "entrada": [
        ("cierre", {}),
        ("anticipada", {"entry.mode": "anticipada", "entry.pre_filter": "estricto", "entry.confirm": "completa"}),
        ("anticipada_suave", {"entry.mode": "anticipada", "entry.pre_filter": "suave", "entry.confirm": "completa"}),
        ("anticipada_precio", {"entry.mode": "anticipada", "entry.pre_filter": "estricto", "entry.confirm": "precio"}),
        ("anticipada_sin_revision", {"entry.mode": "anticipada", "entry.pre_filter": "estricto", "entry.confirm": "ninguna"}),
    ],
    "salidas": [
        ("actual", {}),
        ("colchon_3", {"stops.trail_buffer": 0.03}),
        ("colchon_5", {"stops.trail_buffer": 0.05}),
        ("colchon_8", {"stops.trail_buffer": 0.08}),
        ("cierre_semanal", {"stops.on_close": True}),
        ("sin_reducciones", {"weakness.stage3_reduce": 0.0, "weakness.rs_negative_reduce": 0.0}),
    ],
    "versiones": [   # reglas de cada versión que afectan a la simulación valor a valor
        ("v0", {"entry.min_mrs": 0, "entry.full_first": False, "entry.pyramid": 0}),
        ("v1", {"entry.min_mrs": 10, "entry.full_first": True, "entry.pyramid": 0}),
        ("v2", {"entry.min_mrs": 0, "entry.full_first": True, "entry.pyramid": 0}),
        ("v3", {"entry.min_mrs": 0, "entry.full_first": True, "entry.pyramid": 2}),
    ],
    "v3solo": [("v3", {})],
    "v4solo": [("v4", {})],
    "largo": [("v3", {"entry.scale": "", "risk.strength": None}), ("v4", {})],
    "v4fix": [("v4", {}), ("v4_fix", {"entry.skip_weak_breakouts": True})],
    # idea: stop a un 8 % como máximo y venta por objetivo (N veces el riesgo) en vez de por Fase 3 o debilidad
    "objetivo_a": [
        ("tope8_tp2", {**TOPE8, **SIN_RED, "exits.take_profit_r": 2}),
        ("tope8_tp3", {**TOPE8, **SIN_RED, "exits.take_profit_r": 3}),
        ("tope8_tp4", {**TOPE8, **SIN_RED, "exits.take_profit_r": 4}),
        ("tope8_sin_tp", {**TOPE8, **SIN_RED}),
    ],
    "objetivo_b": [
        ("filtro8_tp3", {"entry.max_risk": 0.08, "entry.max_risk_mode": "filtro", **SIN_RED, "exits.take_profit_r": 3}),
        ("v4_tp3", {**SIN_RED, "exits.take_profit_r": 3}),
        ("tope8_tp3_fijo", {**TOPE8, **SIN_RED, "exits.take_profit_r": 3, "stops.fixed": True, "weakness.stage4_exit": False}),
        ("tope8_tp3_r05", {**TOPE8, **SIN_RED, "exits.take_profit_r": 3, "risk.risk_per_trade": 0.005}),
    ],
    # idea: orden de compra sobre la resistencia en un nivel que deje la fuerza relativa positiva, sin esperar al cierre
    "nivel": [
        ("v4", {}),
        ("nivel", {"entry.mode": "anticipada", "entry.pre_filter": "nivel", "entry.confirm": "ninguna"}),
        ("nivel_fuerza", {"entry.mode": "anticipada", "entry.pre_filter": "nivel", "entry.confirm": "fuerza"}),
        ("nivel_completa", {"entry.mode": "anticipada", "entry.pre_filter": "nivel", "entry.confirm": "completa"}),
    ],
    # idea: stop de compra sobre el máximo de una ruptura fallida de la MM30 (doble techo), con la fuerza relativa
    # negativa durante la ruptura fallida y positiva en el precio de la orden
    "doble": [
        ("doble", {"entry.mode": "anticipada", "entry.pre_filter": "doble", "entry.confirm": "ninguna"}),
        ("doble_fuerza", {"entry.mode": "anticipada", "entry.pre_filter": "doble", "entry.confirm": "fuerza"}),
        ("doble_completa", {"entry.mode": "anticipada", "entry.pre_filter": "doble", "entry.confirm": "completa"}),
        ("doble_cualquiera", {"entry.mode": "anticipada", "entry.pre_filter": "doble_cualquiera",
                              "entry.confirm": "ninguna"}),
    ],
    "gestor": [   # gestor de cartera: cuánto riesgo por operación y cómo repartirlo
        ("v3", {}),
        ("r15", {"risk.risk_per_trade": 0.015}),
        ("fuerza13", {"risk.strength": FUERZA, "risk.risk_per_trade": 0.013}),
        ("tortuga", {"entry.scale": "tortuga"}),
        ("tortuga_r125", {"entry.scale": "tortuga", "risk.risk_per_trade": 0.0125}),
        ("tortuga_fuerza", {"entry.scale": "tortuga", "risk.strength": FUERZA}),
        ("tortuga_fuerza11", {"entry.scale": "tortuga", "risk.strength": FUERZA, "risk.risk_per_trade": 0.011}),
    ],
    "tendencia": [   # otros sistemas tendenciales: contracción previa (Minervini) y máximos de 52 semanas
        ("v3", {}),
        ("vcp10", {"entry.max_tight5": 10}),
        ("vcp14", {"entry.max_tight5": 14}),
        ("max52_5", {"entry.min_high52": -5}),
        ("max52_0", {"entry.min_high52": 0}),
        ("tortuga", {"entry.scale": "tortuga"}),
        ("tortuga_vcp14", {"entry.scale": "tortuga", "entry.max_tight5": 14}),
        ("tortuga_max52", {"entry.scale": "tortuga", "entry.min_high52": -5}),
    ],
    "zonas": [   # promediar por zonas, a la baja y con cierre de lo añadido al volver al precio medio
        ("v3", {}),
        ("zonas", {"entry.scale": "zonas"}),
        ("zonas_tp", {"entry.scale": "zonas", "entry.zonas_tp": True}),
    ],
    "promediar": [   # promediar al alza: empezar con parte y añadir según avanza el precio
        ("v3", {}),
        ("oneil", {"entry.scale": "oneil"}),
        ("tercios", {"entry.scale": "tercios"}),
        ("tortuga", {"entry.scale": "tortuga"}),
        ("tortuga_15", {"entry.scale": "tortuga", "risk.max_position_pct": 0.15}),
    ],
    "primeras": [   # refuerzo de las primeras semanas tras la compra
        ("v3", {}),
        ("be_cierre", {"stops.breakeven": "cierre"}),
        ("be_5", {"stops.breakeven": "pct", "stops.breakeven_pct": 0.05}),
        ("be_10", {"stops.breakeven": "pct", "stops.breakeven_pct": 0.10}),
        ("be_1r", {"stops.breakeven": "r"}),
        ("atr_3", {"stops.chandelier_atr": 3.0}),
        ("parcial_1r", {"stops.scale_out_r": 1.0}),
    ],
    "fase3var": [   # cuánto vender en Fase 3 según el estado del valor
        ("v3", {}),
        ("variable", {"weakness.stage3_variable": "completa"}),
        ("solo_vender_mas", {"weakness.stage3_variable": "solo_mas"}),
    ],
    "fase3": [   # qué hacer al detectar Fase 3 en una posición abierta
        ("v3", {}),
        ("cerrar_100", {"weakness.stage3_reduce": 1.0}),
        ("reducir_25", {"weakness.stage3_reduce": 0.25}),
        ("bajo_media_50", {"weakness.stage3_below_ma": True}),
        ("bajo_media_100", {"weakness.stage3_below_ma": True, "weakness.stage3_reduce": 1.0}),
    ],
    "rsi": [   # debilidad medida con el RSI semanal de 14 semanas
        ("v3", {}),
        ("rsi50_mas", {"weakness.rsi_mode": "bajo50"}),
        ("rsi50_solo", {"weakness.rsi_mode": "bajo50", "weakness.stage3_reduce": 0.0, "weakness.rs_negative_reduce": 0.0}),
        ("rsi_sobrecompra", {"weakness.rsi_mode": "sobrecompra"}),
        ("rsi_divergencia", {"weakness.rsi_mode": "divergencia"}),
        ("rsi_salida40", {"weakness.rsi_mode": "salida40"}),
    ],
    "ronda4b": [   # stops de seguimiento con la ampliación activa (la liquidez ya no está parada)
        ("v3", {}),
        ("colchon_3", {"stops.trail_buffer": 0.03}),
        ("colchon_5", {"stops.trail_buffer": 0.05}),
        ("colchon_8", {"stops.trail_buffer": 0.08}),
        ("sin_reducciones", {"weakness.stage3_reduce": 0.0, "weakness.rs_negative_reduce": 0.0}),
        ("peso_15", {"risk.max_position_pct": 0.15}),
    ],
    "ronda4": [
        ("v2", {"entry.pyramid": 0}),
        ("piramide_1", {"entry.pyramid": 1}),
        ("piramide_2", {"entry.pyramid": 2}),
        ("vol_15", {"entry.breakout_volume_mult": 1.5}),
    ],
    "ronda3": [
        ("v1", {}),
        ("v1_mrs0", {"entry.min_mrs": 0}),
        ("fallida_3", {"exits.fail_weeks": 8, "exits.fail_tolerance": 0.03}),
        ("fallida_0", {"exits.fail_weeks": 8, "exits.fail_tolerance": 0.0}),
        ("tiempo_12", {"exits.time_weeks": 12, "exits.time_min_gain": 0.0}),
        ("tiempo_20", {"exits.time_weeks": 20, "exits.time_min_gain": 0.05}),
    ],
    "mejoras": [
        ("actual", {}),
        ("mrs_5", {"entry.min_mrs": 5}),
        ("mrs_10", {"entry.min_mrs": 10}),
        ("compra_completa", {"entry.full_first": True}),
        ("sin_fase3", {"entry.block_stage3": True}),
        ("combinada", {"entry.min_mrs": 10, "entry.full_first": True}),
    ],
}


def _variant(cfg: dict, changes: dict) -> dict:
    c = json.loads(json.dumps(cfg))
    for key, value in changes.items():
        section, name = key.split(".", 1)
        c[section][name] = value
    return c


def _one(args):
    symbol, daily, bench, variants, years = args
    out = {}
    try:
        for key, cfg in variants:
            res = replay.simulate(symbol, daily, bench, cfg, years)
            if res.get("error"):
                return symbol, {"error": res["error"]}
            out[key] = {"trades": res["trades"], "open": res["open_position"], "misses": res.get("misses", [])}
    except Exception as exc:   # un valor con datos raros no debe parar la prueba
        return symbol, {"error": str(exc)}
    return symbol, out


def by_exit(trades: list[dict]) -> dict:
    groups = {}
    for t in trades:
        groups.setdefault(t["exit_reason"], []).append(t)
    return {k: {x: a[x] for x in ("trades", "win_rate", "avg_result_pct", "account_per_trade", "account_sum", "avg_weeks")}
            for k, a in ((k, aggregate(v)) for k, v in sorted(groups.items()))}


def _add_sector_strength(trades: dict, opened: dict, raw: dict, bench: str, indexes: list[str]) -> None:
    """Añade a cada operación su sector y la fuerza de ese sector la semana anterior a la compra."""
    import bisect
    import io

    import pandas as pd
    import requests
    sector = {}
    for name in indexes:
        html = requests.get(universe.WIKI[name], headers=universe.UA, timeout=30).text
        for t in pd.read_html(io.StringIO(html)):
            cols = {str(c).lower(): c for c in t.columns}
            sym = next((cols[c] for c in cols if "symbol" in c or "ticker" in c), None)
            sec = next((cols[c] for c in cols if "sector" in c), None)
            if sym is not None and sec is not None and 90 <= len(t) <= 600:
                for a, b in zip(t[sym], t[sec]):
                    sector[str(a).strip().replace(".", "-")] = str(b).strip()
                break

    def weekly(sym):
        s = raw[sym]["Close"].dropna()
        if getattr(s.index, "tz", None) is not None:
            s.index = s.index.tz_localize(None)
        return s.resample("W-FRI").last().dropna()

    spy = weekly(bench)
    groups = {}
    for sym, sec in sector.items():
        if sym in raw:
            groups.setdefault(sec, []).append(weekly(sym).pct_change())
    state = {}
    for sec, rets in groups.items():
        idx = (1 + pd.concat(rets, axis=1).mean(axis=1).reindex(spy.index).fillna(0)).cumprod()
        rp = idx / spy
        mrs = (rp / rp.rolling(52, min_periods=30).mean() - 1) * 100
        sma = idx.rolling(30).mean()
        state[sec] = {"dates": [d.strftime("%Y-%m-%d") for d in spy.index], "mrs": mrs.round(1).tolist(),
                      "up": ((idx > sma) & (sma > sma.shift(4))).tolist()}
    for group in list(trades.values()) + list(opened.values()):
        for t in group:
            sec = sector.get(t["symbol"])
            t["sector"] = sec
            st = state.get(sec)
            if st and t.get("flows"):
                i = bisect.bisect_left(st["dates"], t["flows"][0][0]) - 1
                if i >= 0 and st["mrs"][i] == st["mrs"][i]:
                    t["sector_mrs"], t["sector_up"] = st["mrs"][i], bool(st["up"][i])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--volumes", default="")
    ap.add_argument("--tickers", default="", help="vacío: los índices de --universe")
    ap.add_argument("--universe", default="sp500", help="índices separados por comas: sp500, sp400, nasdaq100")
    ap.add_argument("--limit", type=int, default=0, help="solo los primeros N valores de cada índice (prueba rápida)")
    ap.add_argument("--set", dest="overrides", default="")
    ap.add_argument("--name", default="volumen")
    ap.add_argument("--experiment", default="", help="vacío: comparar volúmenes; o un nombre de EXPERIMENTS")
    ap.add_argument("--dump", action="store_true", help="guarda cada operación con sus flujos y cierres semanales")
    args = ap.parse_args(argv)
    cfg = config.load()
    cfg["dump_paths"] = bool(args.dump)
    for item in [x for x in args.overrides.replace(",", " ").split() if "=" in x]:
        key, value = item.split("=", 1)
        section, name = key.split(".", 1)
        cfg[section][name] = type(cfg[section][name])(float(value))
        print(f"REGLA CAMBIADA: {key} = {cfg[section][name]}")
    volumes = [float(x) for x in args.volumes.replace(",", " ").split()] or [2.0, 1.5, 1.2, 1.0, 0.0]
    if args.experiment:
        variants = [(k, _variant(cfg, changes)) for k, changes in EXPERIMENTS[args.experiment]]
    else:
        variants = [(f"{v:g}", _variant(cfg, {"entry.breakout_volume_mult": v})) for v in volumes]
    where = {}
    if args.tickers:
        where = {x.upper(): "manual" for x in args.tickers.replace(",", " ").split()}
    else:
        for name in [x.strip() for x in args.universe.split(",") if x.strip()]:
            members = universe._index(name)
            for t in (members[:args.limit] if args.limit else members):
                where.setdefault(t, name)
    tickers = list(where)
    bench = cfg["benchmark"]["us"]
    raw = data.download_daily(sorted(set(tickers) | {bench}), period=f"{args.years + 3}y")
    if bench not in raw:
        raise SystemExit("sin datos del índice de referencia")
    jobs = [(t, raw[t], raw[bench], variants, args.years) for t in tickers if t in raw]
    keys = [k for k, _ in variants]
    groups = sorted(set(where.values()))
    print(f"{len(tickers)} valores ({', '.join(groups)}), {len(jobs)} con datos; variantes: {keys}")

    trades = {k: [] for k in keys}
    opened = {k: [] for k in keys}
    misses = {k: [] for k in keys}
    errors = []
    with ProcessPoolExecutor() as pool:
        for i, (symbol, res) in enumerate(pool.map(_one, jobs, chunksize=4), 1):
            if "error" in res:
                errors.append(f"{symbol}: {res['error']}")
                continue
            for k in keys:
                trades[k] += [{"symbol": symbol, "universe": where[symbol], **t} for t in res[k]["trades"]]
                if res[k]["open"]:
                    opened[k].append({"symbol": symbol, "universe": where[symbol], **res[k]["open"]})
                misses[k] += [{"symbol": symbol, "universe": where[symbol], **m} for m in res[k].get("misses", [])]
            if i % 100 == 0:
                print(f"  {i}/{len(jobs)} valores", flush=True)

    out = {"years": args.years, "universe": len(jobs), "errors": errors, "variants": {}}
    for g in groups:
        print(f"\n===== {g.upper()} · POR VARIANTE (operaciones cerradas)")
        for k in keys:
            ts = [t for t in trades[k] if t["universe"] == g]
            a = aggregate(ts)
            if not a["trades"]:
                continue
            pw = sum(max(t["weeks"], 1) for t in ts)
            a["per_position_week"] = round(a["account_sum"] / pw, 4)
            a["est_15_positions"] = round(a["account_sum"] / pw * 780, 1)
            a["concurrency"] = concurrency(ts)
            years = {}
            for t in ts:
                years.setdefault(t["entry_date"][:4], []).append(t)
            a["by_year"] = {y: aggregate(x) for y, x in sorted(years.items())}
            a["by_exit"] = by_exit(ts)
            out["variants"][f"{g}:{k}"] = a
            print(f"--- {k}: {json.dumps({x: y for x, y in a.items() if x not in ('by_year', 'by_exit')}, ensure_ascii=False)}")
            print("    por año de entrada: " + " · ".join(
                f"{y}: {s['trades']} op, {s['avg_result_pct']:+.1f} %" for y, s in a["by_year"].items()))
    if errors:
        print(f"\n{len(errors)} valores sin simular: " + "; ".join(errors[:15]))

    out_dir = config.ROOT / "docs" / "backtest"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{args.name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    fields = ["variant", "universe", "symbol", "entry_date", "exit_date", "entry", "exit", "result_pct", "r_multiple",
              "weeks", "tranches", "exit_reason", "invested_pct", "account_pct", "vol_ratio", "mrs", "room_pct",
              "risk_pct", "confirmed"]
    with open(out_dir / f"{args.name}_operaciones.csv", "w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        wr.writeheader()
        for k in keys:
            for t in sorted(trades[k], key=lambda t: (t["entry_date"], t["symbol"])):
                wr.writerow({"variant": k, **t})
    if args.dump:
        try:
            _add_sector_strength(trades, opened, raw, bench, [g for g in groups if g != "manual"])
        except Exception as exc:
            print(f"aviso: sin datos de sector ({exc})")
        b = raw[bench]["Adj Close"].dropna()
        if getattr(b.index, "tz", None) is not None:
            b.index = b.index.tz_localize(None)
        bw = b.resample("W-FRI").last().dropna()
        dump = {"bench": [[d.strftime("%Y-%m-%d"), round(float(v), 2)] for d, v in bw.items()],
                "trades": {k: trades[k] + opened[k] for k in keys},
                "misses": {k: misses[k] for k in keys}}
        dump_dir = config.ROOT / "backtest"
        dump_dir.mkdir(exist_ok=True)
        (dump_dir / f"{args.name}.json").write_text(json.dumps(dump, ensure_ascii=False, separators=(",", ":")),
                                                    encoding="utf-8")


if __name__ == "__main__":
    main()
