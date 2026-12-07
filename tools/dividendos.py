"""Dividendos semanales y cierre sin ajustar por dividendos de las listas históricas, para el laboratorio.

    python -m tools.dividendos salida/ [lista ...]

Escribe dos matrices semanas × valores comprimidas: dividendo.csv.gz (suma de dividendos por acción pagados en
la semana, ya ajustados por splits) y cierre_bruto.csv.gz (cierre ajustado solo por splits). Solo se usa en pruebas.
"""
import sys
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

from bot import data, universe


def download(tickers: list[str], start: str) -> dict[str, pd.DataFrame]:
    out = {}
    for i in range(0, len(tickers), 80):
        part = tickers[i:i + 80]
        for attempt in range(3):
            todo = [t for t in part if t not in out]
            if not todo:
                break
            try:
                df = yf.download(todo, start=start, interval="1d", auto_adjust=False, actions=True,
                                 group_by="ticker", threads=True, progress=False)
            except Exception as exc:
                print(f"  bloque {i}: {exc}", flush=True)
                time.sleep(20)
                continue
            for t in todo:
                try:
                    d = (df[t] if isinstance(df.columns, pd.MultiIndex) else df).dropna(subset=["Close"])
                    if len(d) > 60:
                        out[t] = d
                except KeyError:
                    pass
            if attempt:
                time.sleep(15)
        print(f"  {min(i + 80, len(tickers))}/{len(tickers)}: {len(out)} con datos", flush=True)
        time.sleep(2)
    return out


def weekly(d: pd.DataFrame, last: pd.Timestamp) -> pd.DataFrame:
    if getattr(d.index, "tz", None) is not None:
        d.index = d.index.tz_localize(None)
    div = d["Dividends"].fillna(0.0) if "Dividends" in d else d["Close"] * 0.0
    w = pd.DataFrame({"div": div.resample("W-FRI").sum(), "close": d["Close"].resample("W-FRI").last()})
    w = w.dropna(subset=["close"])
    return w[w.index <= last]


def main():
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    lists = sys.argv[2:] or ["sp500_hist"]
    tickers = sorted({t for name in lists for t in universe._index(name)} | set(universe._index("sp500")) | {"SPY"})
    print(len(tickers), "valores")
    daily = download(tickers, "1997-06-01")
    last = pd.Timestamp(data.last_complete_friday(pd.Timestamp.today().date()))
    week = {t: weekly(d, last) for t, d in daily.items()}
    for name, col, fmt in (("dividendo", "div", "%.6g"), ("cierre_bruto", "close", "%.6g")):
        m = pd.DataFrame({t: w[col] for t, w in week.items()}).sort_index().astype("float64").round(5)
        m.to_csv(dest / f"{name}.csv.gz", compression="gzip", float_format=fmt)
        print(name, m.shape, "pagan algo:", int((m.fillna(0).sum() > 0).sum()) if col == "div" else "")


if __name__ == "__main__":
    main()
