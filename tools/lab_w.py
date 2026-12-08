"""Laboratorio de sistemas Weinstein (fases, fuerza relativa de Mansfield, rupturas con volumen). SOLO PRUEBAS.

Simula semana a semana sobre un índice tal como estaba en cada momento: se decide con el cierre del viernes y se
ejecuta en la apertura de la semana siguiente. Usa los mismos precios y la misma higiene que tools.lab.

    from tools.lab_w import WData, simulate
    d = WData("/tmp/precios", "sp500")
    r = simulate(d, **FINAL)
"""
import numpy as np
import pandas as pd

from tools import lab


class WData(lab.Data):
    def __init__(self, folder, index="sp500", bench="SPY"):
        super().__init__(folder, index)
        read = lambda name: pd.read_csv(f"{folder}/{name}.csv.gz", index_col=0, parse_dates=True).reindex(
            index=self.close.index, columns=self.close.columns)
        self.high_df, self.low_df, self.volume = read("maximo"), read("minimo"), read("volumen")
        self.H, self.L, self.V = (x.to_numpy(float) for x in (self.high_df, self.low_df, self.volume))
        self.bench = self.tickers.index(bench)
        rp = self.close.div(self.close.iloc[:, self.bench], axis=0)
        self.mrs = ((rp / rp.rolling(52, min_periods=52).mean() - 1) * 100).to_numpy(float)   # Mansfield

    def slope_up(self, n=30, k=4):
        s = self.sma(n)
        out = np.full(s.shape, False)
        out[k:] = s[k:] > s[:-k]
        return out

    def prior_high(self, n):
        """Máximo de los cierres de las n semanas anteriores (sin la actual): la resistencia a superar."""
        return self.ind(("prior_high", n), lambda: self.close.shift(1).rolling(n, min_periods=n // 2).max())

    def vol_ratio(self, n=4):
        return self.ind(("vol_ratio", n), lambda: self.volume / self.volume.shift(1).rolling(n, min_periods=n).mean())

    def mrs_change(self, k):
        out = np.full(self.mrs.shape, np.nan)
        out[k:] = self.mrs[k:] - self.mrs[:-k]
        return out


def simulate(d: WData, *, n=20, rs_min=0.0, rank="mrs", breakout=52, fresh=1, vol_mult=None, slope_k=4,
             need_slope=True, market="sma30", market_band=0.0, exit_rule="sma30", exit_band=0.0, rs_exit=None,
             max_ext=None, top_pct=None, stop=None, rotate=None, cap=None, cost=0.0005, start="2000-01-07",
             end=None, subset=None, score=None, lag=0, market_exit=False, rs_rising=None, min_ext=None,
             exit_slope=False, exit_weeks=1, weight=None, exit_pct=None) -> dict:
    """Compra: valor en Fase 2 (cierre sobre la MM30 y MM30 subiendo), fuerza relativa > rs_min, y, si breakout,
    cierre por encima del máximo de las `breakout` semanas anteriores en alguna de las últimas `fresh` semanas
    (con volumen ≥ vol_mult × la media de las 4 previas). Solo con el mercado en fase alcista.
    Venta: según exit_rule ("sma30": cierre bajo la MM30 × (1 − exit_band); "fase4": además MM30 bajando),
    y rs_exit semanas seguidas con fuerza relativa negativa. rotate: cambia la posición más débil por una señal
    cuya fuerza la supere en ese margen."""
    C, O, M = d.C, d.O, d.member
    T, N = C.shape
    sma, up, mrs = d.sma(30), d.slope_up(30, slope_k), d.mrs
    sc = {"mrs": mrs, "mom26": d.mom(26, 4), "mom52": d.mom(52, 4), "vol": d.vol_ratio(4),
          "mrs_chg": d.mrs_change(13)}[rank] if score is None else score
    if lag:
        sc = np.vstack([np.full((lag, N), np.nan), sc[:-lag]])
    b = d.bench
    bsma = d.sma(30)[:, b] if market in ("sma30", "sma30_up") else d.sma(40)[:, b] if market == "sma40" else None
    bup = d.slope_up(30, slope_k)[:, b]
    brk = None
    if breakout:
        ph = d.prior_high(breakout)
        new = C > ph
        if vol_mult:
            new &= d.vol_ratio(4) >= vol_mult
        brk = new.copy()
        for k in range(1, fresh):
            brk[k:] |= new[:-k]
    t0 = next(i for i, x in enumerate(d.dates) if x >= start)
    t1 = T - 1 if end is None else max(i for i, x in enumerate(d.dates) if x <= end)
    money, pos, last, risk_on = 1.0, {}, {}, True
    curve, trades, invested, bought = [], [], [], 0.0
    below = np.zeros(N, int)
    neg = np.zeros(N, int)

    def sell(i, px, date, why):
        nonlocal money
        p = pos.pop(i)
        money += p["sh"] * px * (1 - cost)
        trades.append({"symbol": d.tickers[i], "entry_date": p["date"], "exit_date": date,
                       "result_pct": (px / p["px"] - 1) * 100, "why": why, "weeks": p["w"]})

    for t in range(t0, t1 + 1):
        for i in list(pos):
            if np.isfinite(C[t, i]):
                last[i] = C[t, i]
                pos[i]["w"] += 1
            else:
                sell(i, last[i], d.dates[t], "sin cotización")
        eq = money + sum(p["sh"] * last[i] for i, p in pos.items())
        curve.append((d.dates[t], eq))
        invested.append(1 - money / eq)
        if t == t1:
            break
        if bsma is not None and np.isfinite(bsma[t]):
            risk_on = bool(C[t, b] > bsma[t] * (1 - market_band if risk_on else 1 + market_band))
            if market == "sma30_up":
                risk_on = risk_on and bool(bup[t])
        nxt = lambda i: O[t + 1, i] if np.isfinite(O[t + 1, i]) else C[t, i]
        under = C[t] < sma[t] * (1 - exit_band)
        below = np.where(under, below + 1, 0)
        neg = np.where(mrs[t] < 0, neg + 1, 0)

        pct = {}
        if exit_pct:                              # puesto de cada valor por fuerza dentro del índice (0 = el más fuerte)
            pool = M[t] & d.clean[t] & np.isfinite(sc[t]) & np.isfinite(C[t])
            for i in pos:
                pool[i] = np.isfinite(sc[t, i])
            ids = np.flatnonzero(pool)
            order = ids[np.argsort(-sc[t, ids], kind="stable")]
            pct = {int(i): (k + 1) / len(order) for k, i in enumerate(order)}
        for i in list(pos):
            why = None
            if exit_pct and pct.get(i, 1.0) > exit_pct:
                why = "pierde fuerza"
            elif market_exit and not risk_on:
                why = "mercado bajista"
            elif exit_rule == "sma30" and below[i] >= exit_weeks:
                why = "cierra bajo la MM30"
            elif exit_rule == "fase4" and under[i] and not up[t, i]:
                why = "Fase 4"
            elif exit_slope and not up[t, i] and C[t, i] < sma[t, i]:
                why = "MM30 deja de subir"
            elif rs_exit and neg[i] >= rs_exit:
                why = "fuerza relativa negativa"
            elif stop and C[t, i] < pos[i]["px"] * (1 - stop):
                why = "stop"
            if why:
                sell(i, nxt(i), d.dates[t + 1], why)

        if cap:                                   # recorte de lo que ha crecido por encima del tope
            for i, p in pos.items():
                w = p["sh"] * C[t, i] / eq
                if w > cap * 1.25:
                    cut = p["sh"] * (1 - cap / w)
                    p["sh"] -= cut
                    money += cut * nxt(i) * (1 - cost)

        if not risk_on:
            continue
        ok = (M[t] & d.clean[t] & np.isfinite(sc[t]) & np.isfinite(C[t]) & np.isfinite(sma[t]) & np.isfinite(mrs[t])
              & np.isfinite(O[t + 1]))
        if subset is not None:
            ok &= subset
        stage2 = ok & (C[t] > sma[t])
        if rs_min is not None:
            stage2 &= mrs[t] > rs_min
        if need_slope:
            stage2 &= up[t]
        if rs_rising:
            stage2 &= d.mrs_change(rs_rising)[t] > 0
        if max_ext:
            stage2 &= C[t] <= sma[t] * (1 + max_ext)
        if min_ext:
            stage2 &= C[t] >= sma[t] * (1 + min_ext)
        cand = stage2 & brk[t] if brk is not None else stage2
        if top_pct:                               # solo los líderes: fuerza entre el mejor top_pct del índice
            vals = sc[t][ok]
            if len(vals):
                cand &= sc[t] >= np.quantile(vals, 1 - top_pct)
        idx = [int(i) for i in np.flatnonzero(cand) if int(i) not in pos and int(i) != b]
        idx.sort(key=lambda i: -sc[t, i])
        for i in idx:
            if len(pos) >= n:
                if not rotate:
                    break
                worst = min(pos, key=lambda j: sc[t, j] if np.isfinite(sc[t, j]) else -1e9)
                ws = sc[t, worst] if np.isfinite(sc[t, worst]) else -1e9
                if sc[t, i] < ws + rotate or pos[worst]["w"] < 4:
                    break
                sell(worst, nxt(worst), d.dates[t + 1], "rotación")
            w = weight or 1 / n
            value = min(w * eq, money / (1 + cost))
            if value < 0.25 * w * eq:
                break
            px = O[t + 1, i]
            pos[i] = {"sh": value / px, "px": px, "date": d.dates[t + 1], "w": 0}
            last[i] = C[t, i]
            money -= value * (1 + cost)
            bought += value / eq
    years = (len(curve) - 1) / 52.1775
    return {"curve": curve, "trades": trades, "turnover": bought / years, "invested": float(np.mean(invested)),
            "open": len(pos), "risk_on": risk_on}


# Diseño al que llegó la investigación del 9 de diciembre de 2026 (ver backtest/weinstein_lideres.md)
FINAL = dict(n=20, rank="mom26", need_slope=True, rs_min=0, top_pct=0.10, breakout=26, fresh=4, exit_pct=0.33,
             exit_rule="fase4", cap=0.075, market="sma40", market_band=0.02)


def main():
    import sys
    folder = sys.argv[1] if len(sys.argv) > 1 else "precios"
    d = WData(folder, "sp500")
    print("S&P 500 de cada momento, 2000–2026 (rentabilidad anual / mayor caída; después, por periodos)")
    print(lab.line("S&P 500 (SPY)", {"curve": lab.bench(d)}))
    print(lab.line("todos a partes iguales", {"curve": lab.equal_weight(d)}))
    print(lab.line("rotación por fuerza", lab.simulate(d, **lab.FINAL)))
    print(lab.line("líderes en Fase 2", simulate(d, **FINAL)))
    m, st = WData(folder, "sp400"), "2011-04-01"
    p = [("2011-04-01", "2016-12-30"), ("2016-12-30", "2021-12-31"), ("2021-12-31", "2026-12-31")]
    print("S&P 400 de cada momento, 2011–2026 (fuera de muestra)")
    print(lab.line("S&P 400 (IJH)", {"curve": lab.bench(m, "IJH", st)}, p))
    print(lab.line("todos a partes iguales", {"curve": lab.equal_weight(m, st)}, p))
    print(lab.line("líderes en Fase 2", simulate(m, start=st, **FINAL), p))


if __name__ == "__main__":
    main()
