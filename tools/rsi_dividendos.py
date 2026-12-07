"""Prueba: recompras de importe fijo cada vez que el RSI semanal entra en sobreventa, en pagadoras de dividendo.

    python -m tools.rsi_dividendos [check]

Necesita /tmp/precios (rama datos) y /tmp/dividendos (rama datos-div). Solo se usa en pruebas.
"""
import sys, numpy as np, pandas as pd
from tools import lab

d = lab.Data("/tmp/precios", "sp500")
A, OA = d.close, d.open                                   # ajustados (dividendos reinvertidos)
rd = lambda n: pd.read_csv(f"/tmp/dividendos/{n}.csv.gz", index_col=0, parse_dates=True).reindex(index=A.index, columns=A.columns)
RAW, DIV = rd("cierre_bruto"), rd("dividendo").fillna(0.0)
RAW = RAW.where(A.notna())
dates = A.index; T, N = A.shape
ok = d.member & d.clean

def rsi(close, n=14):
    diff = close.diff(); up = diff.clip(lower=0); dn = (-diff).clip(lower=0)
    au = up.ewm(alpha=1/n, adjust=False, min_periods=n, ignore_na=True).mean()
    ad = dn.ewm(alpha=1/n, adjust=False, min_periods=n, ignore_na=True).mean()
    return (100 - 100/(1 + au/ad)).where(close.notna())
R = rsi(RAW).to_numpy(float)

# --- historial de dividendos con información pasada ---
pays = np.zeros((T, N), bool); since_cut = np.full((T, N), -1.0); paying_w = np.zeros((T, N)); yld = np.full((T, N), np.nan)
cut_ev = np.zeros((T, N), bool)
Dn, RAWn = DIV.to_numpy(float), RAW.ffill().to_numpy(float)
for j in range(N):
    idx = np.nonzero(Dn[:, j] > 0)[0]
    if not len(idx): continue
    reg = []          # (semana, importe) de pagos regulares
    cuts = []         # semanas con recorte o suspensión
    prev_special = None
    for t in idx:
        p = Dn[t, j]
        base = np.median([x for _, x in reg[-4:]]) if reg else None
        if base is not None and p > 2.0 * base:
            if prev_special is not None and 0.9 * prev_special <= p <= 1.1 * prev_special:
                reg.append((t, p)); prev_special = None            # dos pagos altos seguidos: es el nuevo nivel
            else:
                prev_special = p                                    # extraordinario
            continue
        prev_special = None
        if reg:
            if t - reg[-1][0] > 60: cuts.append(reg[-1][0] + 60)    # dejó de pagar más de un año
            elif p < 0.95 * reg[-1][1]: cuts.append(t)
        reg.append((t, p))
    if not reg: continue
    if T - 1 - reg[-1][0] > 60: cuts.append(reg[-1][0] + 60)
    rt = np.array([t for t, _ in reg]); rp = np.array([p for _, p in reg])
    first = rt[0]
    k = np.searchsorted(rt, np.arange(T), side="right") - 1          # último pago regular hasta t
    has = k >= 0
    last_t = np.where(has, rt[np.clip(k, 0, None)], -10**6)
    pays[:, j] = has & (np.arange(T) - last_t <= 60)
    paying_w[:, j] = np.where(has, np.arange(T) - first, 0)
    cnt = k - (np.searchsorted(rt, np.arange(T) - 50, side="right") - 1)
    yld[:, j] = np.where(pays[:, j], rp[np.clip(k, 0, None)] * np.clip(cnt, 1, 12) / RAWn[:, j], np.nan)
    cuts = np.array(sorted(c for c in cuts if c < T), int)
    cut_ev[cuts, j] = True
    kc = np.searchsorted(cuts, np.arange(T), side="right") - 1
    since_cut[:, j] = np.where(kc >= 0, np.arange(T) - cuts[np.clip(kc, 0, None)] if len(cuts) else 0, 10**6)
    since_cut[:, j] = np.where(kc >= 0, since_cut[:, j], 10**6)

def nocut(years): return pays & (paying_w >= 52 * years) & (since_cut >= 52 * years)

if "check" in sys.argv:
    for s in ("KO", "JNJ", "GE", "BAC", "T", "INTC", "PG", "C", "MMM", "COST", "O", "XOM", "F"):
        j = d.tickers.index(s); c = [d.dates[t] for t in np.nonzero(cut_ev[:, j])[0]]
        print(f"{s:5s} paga {pays[-1, j]} rent {yld[-1, j]*100:4.1f}% sin recorte 5a {nocut(5)[-1, j]}  recortes: {c}")
    for y in (2003, 2008, 2012, 2016, 2020, 2024, 2026):
        t = dates.get_loc(dates[dates.year == y][0]); m = ok[t]
        print(y, "miembros con datos", m.sum(), "pagan", (m & pays[t]).sum(), "sin recorte 5a", (m & nocut(5)[t]).sum(), "sin recorte 10a", (m & nocut(10)[t]).sum(),
              "rent>=4%", (m & nocut(5)[t] & (yld[t] >= .04)).sum())
    sys.exit()

An, OAn = A.to_numpy(float), OA.to_numpy(float); Af = A.ffill().to_numpy(float)
spy = d.tickers.index("SPY"); SP = Af[:, spy]
lastobs = np.array([np.nonzero(~np.isnan(An[:, j]))[0].max() if (~np.isnan(An[:, j])).any() else -1 for j in range(N)])

def index_of(mask):
    """Índice a partes iguales de los valores de la máscara (rentabilidad t→t+1 con la composición de t)."""
    r = Af[1:] / Af[:-1] - 1
    m = mask[:-1] & ~np.isnan(r)
    mean = np.where(m.sum(1) > 0, np.nansum(np.where(m, r, 0), 1) / np.maximum(m.sum(1), 1), 0)
    return np.concatenate([[1.0], np.cumprod(1 + mean)])

def irr(flows, final, tN):
    """flows: lista (semana, importe aportado). Tasa anual que iguala aportaciones y valor final."""
    f = np.array(flows, float)
    def npv(r): return (f[:, 1] * (1 + r) ** ((tN - f[:, 0]) / 52.18)).sum() - final
    lo, hi = -0.9, 2.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if npv(mid) > 0: hi = mid
        else: lo = mid
    return mid

def run(name, elig, enter="cae", start="2003-01-03", end=None, X=1000.0, sell_on_cut=False, quiet=False):
    t0 = dates.get_loc(pd.Timestamp(start)); t1 = (dates.get_loc(pd.Timestamp(end)) if end else T - 1)
    prev, cur = R[:-1], R[1:]
    sig = np.zeros((T, N), bool)
    sig[1:] = ((prev >= 30) & (cur < 30)) if enter == "cae" else ((prev < 30) & (cur >= 30))
    sig &= elig & ok
    lots = []
    for t in range(t0, min(t1, T - 1)):
        for j in np.nonzero(sig[t])[0]:
            if j == spy or np.isnan(OAn[t + 1, j]): continue
            lots.append((t + 1, j))
    if not lots: print(name, "sin compras"); return None
    val = 0.0; per = {}; lot_ret = []
    for t, j in lots:
        e = lastobs[j]
        if sell_on_cut:
            c = np.nonzero(cut_ev[t:, j])[0]
            if len(c) and t + c[0] + 1 <= e: e = t + c[0] + 1
        v = X / OAn[t, j] * Af[e, j]
        lot_ret.append(v / X - 1)
        if e < T - 1: v = v / SP[e] * SP[-1]                 # lo que sale (opa, exclusión, recorte) pasa al índice
        val += v; per[j] = per.get(j, [0, 0.0]); per[j][0] += 1; per[j][1] += v
    flows = [(t, X) for t, _ in lots]; inv = X * len(lots)
    out = {"n": len(lots), "names": len(per), "inv": inv, "val": val, "irr": irr(flows, val, T - 1)}
    grp = index_of(elig & ok); allx = index_of(ok)
    for key, ix in (("spy", SP), ("grupo", grp), ("todas", allx)):
        out[key] = irr(flows, sum(X / ix[t] * ix[-1] for t, _ in lots), T - 1)
    # aportación constante semanal del mismo dinero total
    wk = np.arange(t0 + 1, t1 + 1); per_w = inv / len(wk)
    for key, ix in (("dca_spy", SP), ("dca_grupo", grp)):
        out[key] = irr([(t, per_w) for t in wk], sum(per_w / ix[t] * ix[-1] for t in wk), T - 1)
    lr = np.array(lot_ret)
    out["perd"] = (lr < 0).mean(); out["peor"] = np.sort(lr)[:max(1, len(lr) // 20)].mean()
    top = sorted(per.items(), key=lambda kv: -kv[1][0])[:8]
    out["mas"] = ", ".join(f"{d.tickers[j]}×{n}" for j, (n, _) in top)
    by = pd.Series([dates[t].year for t, _ in lots]).value_counts().sort_index()
    out["por_año"] = by.to_dict()
    if not quiet:
        print(f"{name:44s} compras {out['n']:5d} en {out['names']:3d} valores | TIR {out['irr']*100:5.1f}% | mismo dinero y fechas: SPY {out['spy']*100:5.1f}%  grupo {out['grupo']*100:5.1f}%  todas {out['todas']*100:5.1f}% | "
              f"aportando cada semana: SPY {out['dca_spy']*100:5.1f}% grupo {out['dca_grupo']*100:5.1f}% | ×{val/inv:4.2f} | compras hoy en pérdida {out['perd']*100:3.0f}%")
    return out, lots

if __name__ == "__main__":
    allm = np.ones((T, N), bool)
    V = [("todas las del índice", allm), ("pagan dividendo", pays), ("sin recorte en 5 años", nocut(5)), ("sin recorte en 10 años", nocut(10)),
         ("sin recorte 5a y rent. >= 3 %", nocut(5) & (yld >= .03)), ("sin recorte 5a y rent. >= 4 %", nocut(5) & (yld >= .04)),
         ("sin recorte 5a y rent. >= 6 %", nocut(5) & (yld >= .06)), ("no pagan dividendo", ~pays)]
    res = {}
    for name, m in V: res[name] = run(name, m)
    print()
    run("sin recorte 5a, compra al recuperar 30", nocut(5), enter="sube")
    run("sin recorte 5a, vende si recorta", nocut(5), sell_on_cut=True)
    run("rent >= 4 %, vende si recorta", nocut(5) & (yld >= .04), sell_on_cut=True)
    print()
    for a, b in (("2003-01-03", "2009-12-25"), ("2010-01-01", "2015-12-25"), ("2016-01-01", "2021-12-31"), ("2022-01-07", None)):
        run(f"sin recorte 5a, compras {a[:4]}-{(b or '2026')[:4]}", nocut(5), start=a, end=b)
    o, lots = res["sin recorte en 5 años"]
    print("más recompradas:", o["mas"]); print("compras por año:", o["por_año"])
    pd.to_pickle({"lots": lots, "pays": pays, "yld": yld, "cut_ev": cut_ev}, "/tmp/work/acum.pkl")
