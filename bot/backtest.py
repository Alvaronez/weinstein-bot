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
    "versiones": [
        ("v0", {"entry.min_mrs": 0, "entry.full_first": False}),
        ("v1", {}),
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
            out[key] = {"trades": res["trades"], "open": res["open_position"]}
    except Exception as exc:   # un valor con datos raros no debe parar la prueba
        return symbol, {"error": str(exc)}
    return symbol, out


def by_exit(trades: list[dict]) -> dict:
    groups = {}
    for t in trades:
        groups.setdefault(t["exit_reason"], []).append(t)
    return {k: {x: a[x] for x in ("trades", "win_rate", "avg_result_pct", "account_per_trade", "account_sum", "avg_weeks")}
            for k, a in ((k, aggregate(v)) for k, v in sorted(groups.items()))}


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
        b = raw[bench]["Adj Close"].dropna()
        if getattr(b.index, "tz", None) is not None:
            b.index = b.index.tz_localize(None)
        bw = b.resample("W-FRI").last().dropna()
        dump = {"bench": [[d.strftime("%Y-%m-%d"), round(float(v), 2)] for d, v in bw.items()],
                "trades": {k: trades[k] + opened[k] for k in keys}}
        dump_dir = config.ROOT / "backtest"
        dump_dir.mkdir(exist_ok=True)
        (dump_dir / f"{args.name}.json").write_text(json.dumps(dump, ensure_ascii=False, separators=(",", ":")),
                                                    encoding="utf-8")


if __name__ == "__main__":
    main()
