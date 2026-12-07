"""Laboratorio de estrategias de tendencia sobre un índice tal como estaba en cada momento. SOLO PRUEBAS.

Simula semana a semana una cartera que rota hacia los valores con más fuerza:
cada viernes se decide con los datos conocidos hasta ese día y se ejecuta en la apertura de la semana siguiente.

    from tools.lab import Data, simulate, metrics
    d = Data("precios", "sp500")
    r = simulate(d, n=20, look=52, skip=4)
    print(metrics(r["curve"]))

Los precios (ajustados por dividendos y splits) salen de `python -m tools.precios` (rama `datos`).
"""
import collections
import csv
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


class Data:
    def __init__(self, folder, index: str = "sp500"):
        folder = Path(folder)
        read = lambda name: pd.read_csv(folder / f"{name}.csv.gz", index_col=0, parse_dates=True)
        self.close, self.open = read("cierre"), read("apertura")
        self.open = self.open.reindex(index=self.close.index, columns=self.close.columns)
        self.dates = [d.strftime("%Y-%m-%d") for d in self.close.index]
        self.tickers = list(self.close.columns)
        self.C, self.O = self.close.to_numpy(float), self.open.to_numpy(float)
        self.index = index
        self.member = self._membership(index)
        self._cache = {}
        # Higiene de datos, solo con información pasada: Yahoo reutiliza símbolos de empresas desaparecidas.
        # Se descarta un valor mientras tenga saltos semanales de más del 80 % en el último año o se negocie
        # muy poco para ser miembro del índice (señal de que el símbolo es hoy de otra empresa).
        ret = self.close.pct_change(fill_method=None).abs()
        calm = ~(ret.rolling(52, min_periods=1).max() > 0.8)
        money = (self.close * read("volumen").reindex(index=self.close.index, columns=self.close.columns))
        liquid = money.rolling(26, min_periods=8).median() >= (2e7 if index == "sp500" else 4e6)
        self.clean = (calm & liquid).to_numpy(bool)

    def _membership(self, index: str) -> np.ndarray:
        iv = collections.defaultdict(list)
        if index == "sp500":
            for r in csv.DictReader(open(ROOT / "universe" / "sp500_intervals.csv")):
                iv[r["ticker"].replace(".", "-")].append((r["start_date"], r["end_date"] or "9999"))
            # los miembros actuales cuentan desde su fecha de entrada aunque hayan cambiado de símbolo
            for r in csv.DictReader(open(ROOT / "universe" / "sp500_added.csv")):
                if r["d"]:
                    iv[r["sym"]].append((r["d"], "9999"))
        else:
            for r in csv.DictReader(open(ROOT / "universe" / "sp1000_intervals.csv")):
                if r["index"] == index:
                    iv[r["ticker"]].append((r["start_date"], r["end_date"] or "9999"))
        dates = np.array(self.dates)
        m = np.zeros(self.C.shape, bool)
        for j, t in enumerate(self.tickers):
            for a, b in iv.get(t, []):
                m[:, j] |= (dates >= a) & (dates <= b)
        return m

    def ind(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn().to_numpy(float)
        return self._cache[key]

    def sma(self, n):
        return self.ind(("sma", n), lambda: self.close.rolling(n, min_periods=n).mean())

    def mom(self, look, skip):
        return self.ind(("mom", look, skip), lambda: self.close.shift(skip) / self.close.shift(skip + look) - 1)

    def vol(self, n):
        return self.ind(("vol", n), lambda: self.close.pct_change(fill_method=None).rolling(n, min_periods=n // 2).std())

    def high(self, n):
        return self.ind(("high", n), lambda: self.close.rolling(n, min_periods=n // 2).max())

    def slope(self, n):
        """Pendiente anualizada de la regresión exponencial × R² (momentum de Clenow)."""
        def fn():
            y = np.log(self.close)
            x = np.arange(n) - (n - 1) / 2
            sxx = float((x ** 2).sum())
            out = pd.DataFrame(np.nan, index=y.index, columns=y.columns)
            arr = y.to_numpy(float)
            for t in range(n - 1, len(arr)):
                win = arr[t - n + 1:t + 1]
                mean = win.mean(axis=0)
                b = (x[:, None] * (win - mean)).sum(axis=0) / sxx
                ss = ((win - mean) ** 2).sum(axis=0)
                r2 = np.where(ss > 0, b ** 2 * sxx / np.where(ss > 0, ss, 1), 0.0)
                out.iloc[t] = (np.exp(b * 52) - 1) * r2
            return out
        return self.ind(("slope", n), fn)

    def score(self, rank, look, skip):
        if rank == "ret":
            return self.mom(look, skip)
        if rank == "radj":      # subida dividida por lo que se mueve el valor
            return self.mom(look, skip) / (self.vol(look) * np.sqrt(52))
        if rank == "combo":     # media de la subida a 6 y a 12 meses
            return (self.mom(26, skip) + self.mom(52, skip)) / 2
        if rank == "slope":
            return self.slope(look // 2)
        if rank == "high":      # cercanía al máximo del periodo
            return self.C / self.high(look) - 1
        raise ValueError(rank)


def simulate(d: Data, *, n=20, look=52, skip=4, rank="ret", trend=30, buy_pct=0.10, exit_pct=0.33,
             exit_sma=True, regime="no_buys", regime_ma=40, size="eq", cap=0.10, every=1, cost=0.0005,
             cash=None, stop=None, start="2000-01-07", end=None, vol_n=26, max_vol=None, reb=None,
             regime_band=0.0, regime_every=1, subset=None, score=None, lag=0, trail=None,
             exit_sma_off=None) -> dict:
    """subset: máscara de valores (pruebas con submuestras); score: matriz de puntuación alternativa (placebo);
    lag: semanas de retraso entre la señal y la decisión (prueba de fragilidad)."""
    C, O, M = d.C, d.O, d.member
    T, N = C.shape
    score = d.score(rank, look, skip) if score is None else score
    if lag:
        score = np.vstack([np.full((lag, N), np.nan), score[:-lag]])
    sma = d.sma(trend) if trend else None
    vol = d.vol(vol_n)
    spy = d.tickers.index("SPY")
    reg = d.sma(regime_ma)[:, spy] if regime else None
    cash_r = None
    if cash:
        cc = C[:, d.tickers.index(cash)]
        cash_r = np.nan_to_num(cc[1:] / cc[:-1] - 1)
    t0 = next(i for i, x in enumerate(d.dates) if x >= start)
    t1 = T - 1 if end is None else max(i for i, x in enumerate(d.dates) if x <= end)
    money, pos, last, risk_on = 1.0, {}, {}, True
    curve, trades, bought, invested = [], [], 0.0, []

    def sell(i, px, date, why):
        nonlocal money
        p = pos.pop(i)
        money += p["sh"] * px * (1 - cost)
        trades.append({"symbol": d.tickers[i], "entry_date": p["date"], "exit_date": date,
                       "result_pct": (px / p["px"] - 1) * 100, "why": why})

    for t in range(t0, t1 + 1):
        for i in list(pos):                     # sin cotización: se cierra al último precio conocido
            if np.isfinite(C[t, i]):
                last[i] = C[t, i]
                pos[i]["peak"] = max(pos[i]["peak"], C[t, i])
            else:
                sell(i, last[i], d.dates[t], "sin cotización")
        eq = money + sum(p["sh"] * last[i] for i, p in pos.items())
        curve.append((d.dates[t], eq))
        invested.append(1 - money / eq)
        if t == t1:
            break
        if cash_r is not None:
            money *= 1 + cash_r[t]
        if (t - t0) % every:
            continue
        sc = score[t]
        ok = M[t] & np.isfinite(sc) & np.isfinite(C[t]) & d.clean[t]
        if subset is not None:
            ok &= subset
        if max_vol:
            ok &= vol[t] * np.sqrt(52) <= max_vol
        pool = ok.copy()
        for i in pos:
            pool[i] = np.isfinite(sc[i])
        idx = np.flatnonzero(pool)
        order = idx[np.argsort(-sc[idx], kind="stable")]
        pct = {int(i): (k + 1) / len(order) for k, i in enumerate(order)}
        if reg is not None and (t - t0) % regime_every == 0 and np.isfinite(reg[t]):
            # con banda: entra en modo alcista por encima de media × (1 + banda) y sale por debajo de media × (1 − banda)
            risk_on = bool(C[t, spy] > reg[t] * (1 - regime_band if risk_on else 1 + regime_band))
        nxt = lambda i: O[t + 1, i] if np.isfinite(O[t + 1, i]) else C[t, i]

        for i in list(pos):                     # ventas
            why = None
            if regime == "exit" and not risk_on:
                why = "mercado bajista"
            elif i not in pct or pct[i] > exit_pct:
                why = "pierde fuerza"
            elif exit_sma and sma is not None and C[t, i] < sma[t, i]:
                why = "pierde la media"
            elif exit_sma_off and not risk_on and C[t, i] < d.sma(exit_sma_off)[t, i]:
                why = "pierde la media con el mercado bajista"
            elif stop and C[t, i] < pos[i]["px"] * (1 - stop):
                why = "stop"
            elif trail and C[t, i] < pos[i]["peak"] * (1 - trail):
                why = "cae desde máximos"
            if why:
                sell(i, nxt(i), d.dates[t + 1], why)

        if reb and (t - t0) % reb == 0:         # recorte de lo que ha crecido por encima del tope
            for i, p in pos.items():
                w = p["sh"] * C[t, i] / eq
                if w > cap * 1.25:
                    cut = p["sh"] * (1 - cap / w)
                    p["sh"] -= cut
                    money += cut * nxt(i) * (1 - cost)

        if risk_on or not regime:               # compras
            medvol = np.nanmedian(vol[t][ok]) if size == "ivol" and ok.any() else None
            for i in order:
                if len(pos) >= n or pct[int(i)] > buy_pct:
                    break
                i = int(i)
                if i in pos or not ok[i] or not np.isfinite(O[t + 1, i]):
                    continue
                if sma is not None and not C[t, i] > sma[t, i]:
                    continue
                w = 1 / n
                if size == "ivol" and np.isfinite(vol[t, i]) and vol[t, i] > 0:
                    w = min(cap, max(0.5 / n, medvol / vol[t, i] / n))
                value = min(w * eq, money / (1 + cost))
                if value < 0.25 * w * eq:
                    break
                px = O[t + 1, i]
                pos[i] = {"sh": value / px, "px": px, "date": d.dates[t + 1], "peak": px}
                last[i] = C[t, i]
                money -= value * (1 + cost)
                bought += value / eq
    years = (len(curve) - 1) / 52.1775
    eq = curve[-1][1]
    held = sorted(({"symbol": d.tickers[i], "since": p["date"], "weight": p["sh"] * last[i] / eq * 100,
                    "result_pct": (last[i] / p["px"] - 1) * 100} for i, p in pos.items()), key=lambda x: -x["weight"])
    return {"curve": curve, "trades": trades, "turnover": bought / years, "invested": float(np.mean(invested)),
            "open": len(pos), "positions": held, "risk_on": risk_on, "cash": money / eq * 100}


def metrics(curve, a=None, z=None) -> dict:
    c = [(f, e) for f, e in curve if (a is None or f >= a) and (z is None or f <= z)]
    eq = np.array([e for _, e in c])
    years = (len(eq) - 1) / 52.1775
    r = eq[1:] / eq[:-1] - 1
    peak = np.maximum.accumulate(eq)
    cagr = (eq[-1] / eq[0]) ** (1 / years) - 1
    volat = r.std() * np.sqrt(52)
    return {"cagr": cagr * 100, "dd": float((eq / peak - 1).min()) * 100, "vol": volat * 100,
            "sharpe": (r.mean() * 52) / volat if volat else 0.0}


def bench(d: Data, ticker="SPY", start="2000-01-07", end=None):
    j = d.tickers.index(ticker)
    return [(f, d.C[t, j]) for t, f in enumerate(d.dates)
            if f >= start and (end is None or f <= end) and np.isfinite(d.C[t, j])]


PERIODS = [("2000-01-07", "2010-01-01"), ("2010-01-01", "2016-12-02"), ("2016-12-02", "2026-12-31")]


def line(name, r, periods=PERIODS) -> str:
    m = metrics(r["curve"])
    out = f"{name:28s} {m['cagr']:5.1f} / {m['dd']:6.1f}  sh {m['sharpe']:.2f} |"
    for a, z in periods:
        k = metrics(r["curve"], a, z)
        out += f" {k['cagr']:5.1f}/{k['dd']:5.1f} |"
    if "trades" in r:
        res = [t["result_pct"] for t in r["trades"]]
        out += (f" inv {r['invested'] * 100:3.0f}% rot {r['turnover']:.1f}×  ops {len(res)}"
                f" gana {np.mean([x > 0 for x in res]) * 100:.0f}% media {np.mean(res):.1f}%")
    return out


def equal_weight(d: Data, start="2000-01-07", mask=None):
    """Vara de medir: todos los miembros disponibles del índice a partes iguales, sin costes.
    Lleva el mismo sesgo de datos que cualquier estrategia probada con estos precios."""
    C = d.C
    t0 = next(i for i, x in enumerate(d.dates) if x >= start)
    eq, curve = 1.0, [(d.dates[t0], 1.0)]
    for t in range(t0, len(d.dates) - 1):
        ok = d.member[t] & np.isfinite(C[t]) & d.clean[t]
        if mask is not None:
            ok &= mask[t]
        r = np.nan_to_num(C[t + 1, ok] / C[t, ok] - 1)
        eq *= 1 + (r.mean() if ok.any() else 0.0)
        curve.append((d.dates[t + 1], eq))
    return curve


# Diseño al que llegó la investigación del 5 de diciembre de 2026 (ver backtest/rotacion.md)
FINAL = dict(n=20, look=26, skip=4, rank="ret", trend=30, buy_pct=0.10, exit_pct=0.33, exit_sma=False,
             regime="no_buys", regime_ma=40, regime_band=0.02, reb=1, cap=0.075)


def main():
    import sys
    folder = sys.argv[1] if len(sys.argv) > 1 else "precios"
    d = Data(folder, "sp500")
    print("S&P 500 de cada momento, 2000–2026 (rentabilidad anual / mayor caída; después, por periodos)")
    print(line("S&P 500 (SPY)", {"curve": bench(d)}))
    print(line("todos a partes iguales", {"curve": equal_weight(d)}))
    print(line("rotación por fuerza", simulate(d, **FINAL)))
    m, st = Data(folder, "sp400"), "2011-04-01"
    p = [("2011-04-01", "2016-12-30"), ("2016-12-30", "2021-12-31"), ("2021-12-31", "2026-12-31")]
    print("S&P 400 de cada momento, 2011–2026 (fuera de muestra)")
    print(line("S&P 400 (IJH)", {"curve": bench(m, "IJH", st)}, p))
    print(line("todos a partes iguales", {"curve": equal_weight(m, st)}, p))
    print(line("rotación por fuerza", simulate(m, start=st, **FINAL), p))


if __name__ == "__main__":
    main()
