"""Precios semanales ajustados (con dividendos y splits) de las listas históricas, para el laboratorio de estrategias.

    python -m tools.precios salida/ [lista ...]

Escribe por cada campo una matriz semanas × valores comprimida: cierre.csv.gz, apertura.csv.gz, maximo.csv.gz,
minimo.csv.gz y volumen.csv.gz. Solo se usa en pruebas.
"""
import sys
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

from bot import data, universe

EXTRA = ["SPY", "IJH", "IJR", "QQQ", "SHY", "IEF", "TLT", "GLD", "BIL"]


def download(tickers: list[str], start: str) -> dict[str, pd.DataFrame]:
    out = {}
    for i in range(0, len(tickers), 80):
        part = tickers[i:i + 80]
        for attempt in range(3):
            todo = [t for t in part if t not in out]
            if not todo:
                break
            try:
                df = yf.download(todo, start=start, interval="1d", auto_adjust=True, group_by="ticker",
                                 threads=True, progress=False)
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


def main():
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    lists = sys.argv[2:] or ["sp500_hist", "sp400_hist"]
    tickers = sorted({t for name in lists for t in universe._index(name)} | set(universe._index("sp500")) | set(EXTRA))
    print(len(tickers), "valores")
    daily = download(tickers, "1997-06-01")
    today = pd.Timestamp.today().date()
    fields = {"cierre": "close", "apertura": "open", "maximo": "high", "minimo": "low", "volumen": "volume"}
    weekly = {t: data.to_weekly(d, today) for t, d in daily.items()}
    for name, col in fields.items():
        m = pd.DataFrame({t: w[col] for t, w in weekly.items()}).sort_index()
        m = m.round(0) if col == "volume" else m.astype("float64").round(4)
        m.to_csv(dest / f"{name}.csv.gz", compression="gzip", float_format="%.6g")
        print(name, m.shape)
    missing = [t for t in tickers if t not in weekly]
    (dest / "sin_datos.txt").write_text("\n".join(missing) + "\n", encoding="utf-8")
    print("sin datos:", len(missing))


if __name__ == "__main__":
    main()
