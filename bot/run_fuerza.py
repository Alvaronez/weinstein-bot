"""Segundo sistema, rotación por fuerza (R-F): ejecuta en la simulación las órdenes pendientes, valora la
cartera y, si hay una semana nueva completa, decide las órdenes de la siguiente. No usa bróker ni claves.

    python -m bot.run_fuerza [--dry-run]

Se puede lanzar cualquier día y las veces que haga falta: cada orden se ejecuta una sola vez y cada semana se
decide una sola vez.
"""
import argparse
import datetime as dt
import json

import pandas as pd

from . import config, data, fuerza, universe

STATE = config.ROOT / "state" / "fuerza.json"
DOCS = config.ROOT / "docs"
INDEX = "SPY"


def _naive(d: pd.DataFrame) -> pd.DataFrame:
    if getattr(d.index, "tz", None) is not None:
        d = d.copy()
        d.index = d.index.tz_localize(None)
    return d


def weekly_adj(daily: pd.DataFrame, friday: dt.date) -> pd.Series:
    """Cierre semanal ajustado por dividendos (el mismo dato que usó la prueba histórica)."""
    col = "Adj Close" if "Adj Close" in daily.columns else "Close"
    w = daily[col].dropna().resample("W-FRI").last().dropna()
    return w[w.index <= pd.Timestamp(friday)]


def dividends(symbols: list[str]) -> dict:
    """Dividendos recientes de las posiciones abiertas. Si Yahoo falla, no se abona nada en esta pasada."""
    if not symbols:
        return {}
    try:
        import yfinance as yf
        df = yf.download(symbols, period="3mo", interval="1d", auto_adjust=False, actions=True,
                         group_by="ticker", threads=True, progress=False)
        out = {}
        for s in symbols:
            d = df[s] if isinstance(df.columns, pd.MultiIndex) else df
            if "Dividends" in d.columns:
                paid = d["Dividends"].dropna()
                out[s] = [(i.strftime("%Y-%m-%d"), float(v)) for i, v in paid[paid > 0].items()]
        return out
    except Exception as exc:
        print(f"  aviso: no se pudieron leer los dividendos ({exc})")
        return {}


def publish(state: dict, p: dict, daily: dict, today: dt.date, now: str) -> dict:
    """Escribe docs/fuerza.json y las velas de cada valor en cartera o con orden."""
    eq = state["equity"][-1]["eq"] if state["equity"] else state["cash"]
    rank = {r["symbol"]: r for r in state.get("ranking", [])}
    positions = []
    for s, q in state["positions"].items():
        value = q["qty"] * q["ref_px"]
        r = rank.get(s, {})
        positions.append({"symbol": s, "since": q["entry_date"], "qty": round(q["qty"], 4),
                          "entry": round(q["entry_px"], 2), "price": round(q["ref_px"], 2),
                          "pnl_pct": round((q["ref_px"] / q["entry_px"] - 1) * 100, 2),
                          "weight_pct": round(value / eq * 100, 2), "rank": r.get("rank"), "score": r.get("score")})
    positions.sort(key=lambda x: -x["weight_pct"])

    curve, spy_ret = [], None
    if state["equity"]:
        try:
            spy = _naive(data.adj_close(INDEX, state["equity"][0]["d"]).to_frame("c"))["c"]
        except Exception as exc:
            print(f"  aviso: sin serie del índice para la curva ({exc})")
            spy = None
        base = None
        for e in state["equity"]:
            v = None
            if spy is not None:
                upto = spy[spy.index <= pd.Timestamp(e["d"])]
                if len(upto):
                    base = base or float(upto.iloc[-1])
                    v = round(float(upto.iloc[-1]) / base * 100, 2)
            curve.append({"d": e["d"], "bot": round(e["eq"] / p["capital"] * 100, 2), "spy": v})
        spy_ret = None if curve[-1]["spy"] is None else round(curve[-1]["spy"] - 100, 2)

    week = state["weeks"][0] if state["weeks"] else None
    out = {
        "updated": now, "start": state["start"], "week": state["week"], "params": p,
        "market": state.get("market"), "text": week["text"] if week else [],
        "orders": week["orders"] if week else [],
        "summary": {"equity": round(eq, 2), "return_pct": round((eq / p["capital"] - 1) * 100, 2),
                    "spy_return_pct": spy_ret, "cash_pct": round(state["cash"] / eq * 100, 1),
                    "positions": len(positions), "ranked": state.get("rank_n", 0)},
        "positions": positions, "ranking": state.get("ranking", []), "curve": curve,
        "fills": state["fills"][-40:][::-1], "trades": state["trades"][::-1], "weeks": state["weeks"],
    }
    (DOCS / "fuerza.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (DOCS / "avisos.xml").write_text(fuerza.feed(state["weeks"], state.get("url", "")), encoding="utf-8")

    folder = DOCS / "velas2"
    folder.mkdir(exist_ok=True)
    recent = (today - dt.timedelta(weeks=26)).isoformat()
    wanted = (set(state["positions"]) | {o["symbol"] for o in state["pending"]}
              | {t["symbol"] for t in state["trades"] if t["exit_date"] >= recent})
    for s in sorted(wanted):
        if s not in daily:
            continue
        w = data.to_weekly(daily[s], today)
        w["sma"] = w["close"].rolling(p["trend"], min_periods=p["trend"]).mean()
        t = w.tail(80)
        num = lambda x: None if pd.isna(x) else round(float(x), 2)
        events = [{"date": f["date"], "side": f["side"], "qty": f["qty"], "price": f["price"],
                   "why": "" if f["side"] == "buy" else f["kind"]} for f in state["fills"] if f["symbol"] == s]
        doc = {"symbol": s, "date": state["week"],
               "candles": [[d.strftime("%Y-%m-%d"), num(o), num(h), num(lo), num(c)]
                           for d, o, h, lo, c in zip(t.index, t["open"], t["high"], t["low"], t["close"])],
               "sma": [num(x) for x in t["sma"]], "stop": None, "zone": None, "events": events}
        (folder / f"{s}.json").write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")),
                                          encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="calcula y enseña, pero no guarda nada")
    ap.add_argument("--force", action="store_true", help="vuelve a decidir la última semana completa (mantenimiento)")
    args = ap.parse_args()

    cfg = config.load()
    p = fuerza.params(cfg)
    now = dt.datetime.now(dt.timezone.utc)
    today, iso = now.date(), now.date().isoformat()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else fuerza.new_state(iso, p)

    friday = data.last_complete_friday(today)
    due = friday.isoformat() > state["week"] or args.force
    state["url"] = (cfg.get("web") or {}).get("url", "")
    held = sorted(set(state["positions"]) | {o["symbol"] for o in state["pending"]})
    members = universe._index("sp500") if due else []
    tickers = sorted(set(members) | set(held) | {INDEX})
    print(f"Rotación por fuerza · {iso} · {'decisión de la semana del ' + friday.isoformat() if due else 'solo valoración'}"
          f" · {len(tickers)} valores")
    daily = {t: _naive(d) for t, d in data.download_daily(tickers, period="3y").items()}
    if INDEX not in daily:
        raise SystemExit("sin datos del índice: no se hace nada")

    def close_at(s, date):
        d = daily.get(s)
        if d is None or pd.Timestamp(date) not in d.index:
            return None
        return float(d["Close"].loc[pd.Timestamp(date)])

    for s in fuerza.adjust_splits(state, close_at):
        print(f"  {s}: títulos ajustados por un split")

    opens = {}
    for o in state["pending"]:
        d = daily.get(o["symbol"])
        if d is None:
            if o["side"] == "sell" and o["symbol"] in state["positions"]:     # sin cotización: al último precio
                opens[o["symbol"]] = (iso, state["positions"][o["symbol"]]["ref_px"])
            continue
        after = d[d.index > pd.Timestamp(o["after"])].dropna(subset=["Open"])
        if len(after):
            opens[o["symbol"]] = (after.index[0].strftime("%Y-%m-%d"), float(after["Open"].iloc[0]))
    for f in fuerza.fill(state, opens, p):
        print(f"  ejecutada: {f['kind']} de {f['symbol']} a {f['price']} el {f['date']}")

    paid = fuerza.credit_dividends(state, dividends(sorted(state["positions"])))
    if paid:
        print(f"  dividendos abonados: {paid:.2f} $")

    last = daily[INDEX].index[-1].strftime("%Y-%m-%d")
    closes = {s: (d.index[-1].strftime("%Y-%m-%d"), float(d["Close"].iloc[-1])) for s, d in daily.items()}
    eq = fuerza.mark(state, closes, last)

    if due:
        closes_w = pd.DataFrame({t: weekly_adj(d, friday) for t, d in daily.items()}).sort_index()
        market = fuerza.regime(closes_w[INDEX].dropna(), p)
        rank = fuerza.ranking(closes_w, members, p)
        if len(rank) < 300:
            raise SystemExit(f"solo {len(rank)} valores clasificados: datos incompletos, no se decide nada")
        orders = fuerza.decide(state, rank, market["risk_on"], {s: v[1] for s, v in closes.items()}, p)
        for o in orders:
            state["seq"] += 1
            o.update(id=state["seq"], after=iso, week=friday.isoformat())
        state["pending"] = orders
        state.update(week=friday.isoformat(), risk_on=market["risk_on"], market=market, rank_n=len(rank))
        top = max(1, int(len(rank) * p["buy_pct"]))
        keep = set(state["positions"]) | {o["symbol"] for o in orders}
        state["ranking"] = [{**r, "held": r["symbol"] in state["positions"]} for r in rank
                            if r["rank"] <= top or r["symbol"] in keep]
        n = len(rank)
        full = {"date": friday.isoformat(), "n": n, "buy_top": int(n * p["buy_pct"]), "keep_top": int(n * p["exit_pct"]),
                "items": [{"s": r["symbol"], "k": r["rank"], "f": r["score"], "a": r["above"], "d": r["over_sma_pct"],
                           "h": r["symbol"] in state["positions"]} for r in rank]}
        if not args.dry_run:
            (DOCS / "fuerza_lista.json").write_text(json.dumps(full, ensure_ascii=False, separators=(",", ":")),
                                                    encoding="utf-8")
        entry = {"date": friday.isoformat(), "text": fuerza.week_text(market, orders, state, eq, len(rank), p),
                 "orders": [{"symbol": o["symbol"], "kind": fuerza.order_label(o), "reason": o["reason"]}
                            for o in orders]}
        state["weeks"] = ([entry] + [w for w in state["weeks"] if w["date"] != entry["date"]])[:104]
        for line in entry["text"]:
            print("  " + line)
        for o in entry["orders"]:
            print(f"    {o['symbol']}: {o['kind']} · {o['reason']}")

    print(f"  patrimonio {eq:,.0f} $ · liquidez {state['cash'] / eq * 100:.0f} % · {len(state['positions'])} posiciones")
    if args.dry_run:
        print("  ensayo: no se guarda nada")
        return
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    publish(state, p, daily, today, now.strftime("%Y-%m-%d %H:%M UTC"))


if __name__ == "__main__":
    main()
