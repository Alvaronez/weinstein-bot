import datetime as dt

import numpy as np
import pandas as pd

from bot import replay

from .helpers import CFG, STAGE2_SETUP, ramp, series, spike


def daily_from(weekly):
    """Cinco sesiones por semana que reproducen cada vela semanal."""
    rows = []
    for day, r in weekly.iterrows():
        path = [r["open"], r["low"], r["high"], (r["open"] + r["close"]) / 2, r["close"]]
        prev = r["open"]
        for k, px in enumerate(path):
            rows.append((day - pd.Timedelta(days=4 - k), prev, max(prev, px), min(prev, px), px, r["volume"] / 5))
            prev = px
    return pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"]).set_index("Date")


def run(closes, vol):
    w = series(closes, vol)
    bench = series([100.0] * len(closes))
    return replay.simulate("TEST", daily_from(w), daily_from(bench), CFG, years=3, today=dt.date(2026, 11, 21))


def test_compra_gestion_y_salida():
    closes = (STAGE2_SETUP + [104, 106, 103, 101.5, 105] + ramp(107, 140, 14) + [133, 130, 136, 141, 144]
              + ramp(143, 95, 22))
    vol = [1e6] * len(closes)
    vol[len(STAGE2_SETUP)] = 2.6e6
    res = run(closes, vol)
    kinds = [e["type"] for e in res["events"]]
    kinds = kinds[kinds.index("senal"):]              # antes solo hay rupturas sin volumen
    assert kinds.count("compra") == 2                                  # confirmación y retroceso
    assert "stop_sube" in kinds
    assert kinds[-1] in ("stop", "salida") and res["open_position"] is None
    (trade,) = res["trades"]
    assert trade["tranches"] == 2 and trade["result_pct"] > 0 and trade["entry"] < trade["exit"]
    assert res["summary"]["trades"] == 1 and res["summary"]["wins"] == 1
    assert len(res["chart"]) > 100 and res["stops"]


def test_ruptura_sin_volumen_queda_registrada_y_no_compra():
    closes = STAGE2_SETUP + [104, 106, 108, 110, 112]
    res = run(closes, [1e6] * len(closes))
    assert res["events"] and {e["type"] for e in res["events"]} == {"descartada"}
    assert all("sin volumen" in e["text"] for e in res["events"]) and not res["trades"]


def test_posicion_abierta_al_final():
    closes = STAGE2_SETUP + [104, 106, 108]
    vol = [1e6] * len(closes)
    vol[len(STAGE2_SETUP)] = 2.6e6
    res = run(closes, vol)
    assert res["open_position"] and res["open_position"]["result_pct"] > 0
    assert "POSICIÓN ABIERTA" in replay.report(res)


def test_variantes_de_volumen():
    closes = STAGE2_SETUP + [104, 106, 108, 110, 112]
    w, bench = series(closes, [1e6] * len(closes)), series([100.0] * len(closes))
    res = replay.simulate_variants("TEST", daily_from(w), daily_from(bench), CFG, 3, [2.0, 0.0],
                                   today=dt.date(2026, 11, 21))
    assert res["variant_order"] == ["2", "0"]
    assert not res["variants"]["2"]["open_position"]            # con la regla actual no compra
    assert res["variants"]["0"]["open_position"]                # sin filtro de volumen, sí
    assert res["summary"] == res["variants"]["2"]["summary"] and res["chart"]


def test_backtest_agrega_operaciones():
    from bot import backtest
    ts = [{"result_pct": 40.0, "r_multiple": 2.0, "account_pct": 2.0, "weeks": 30, "vol_ratio": 2.5,
           "entry_date": "2024-01-05", "exit_date": "2024-08-02"},
          {"result_pct": -10.0, "r_multiple": -1.0, "account_pct": -1.0, "weeks": 3, "vol_ratio": 0.8,
           "entry_date": "2024-03-01", "exit_date": "2024-03-22"}]
    a = backtest.aggregate(ts)
    assert a["trades"] == 2 and a["win_rate"] == 50.0 and a["avg_r"] == 0.5 and a["quick_fail_pct"] == 50.0
    assert backtest.concurrency(ts)["max"] == 2
    b = backtest.buckets(ts, "vol_ratio", backtest.VOL_BUCKETS)
    assert b[0]["trades"] == 1 and b[4]["trades"] == 1
