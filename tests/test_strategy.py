import pandas as pd

from bot import strategy

from .helpers import (BASE, BREAKOUT, CFG, LIVE, OVERHEAD, PULLBACK, STAGE2_SETUP, STAGE3, STAGE4,
                      analyzed, ramp, spike)


def pos(w, stop=None, flags=None, weeks_ago=5):
    return {"stop": stop, "entry_date": w.index[-weeks_ago].strftime("%Y-%m-%d"),
            "flags": list(flags or [])}


def test_r_e2_ruptura_confirmada_compra_en_confirmacion_y_en_retroceso():
    setup, reason, _ = strategy.check_entry(analyzed(BREAKOUT, spike(BREAKOUT)), CFG)
    assert setup, reason
    conf, pull = setup["orders"]
    assert (conf["kind"], pull["kind"]) == ("confirmación", "retroceso")
    assert conf["limit"] == 105.04                       # cierre 104 + 1 %
    assert pull["limit"] == 102.01                       # nivel roto 101 + 1 %
    assert setup["stop"] < 101 and "subida libre" in setup["reason"]


def test_r_e3_semanas_despues_solo_queda_el_retroceso():
    setup, reason, _ = strategy.check_entry(analyzed(PULLBACK, spike(PULLBACK, 2)), CFG)
    assert setup, reason
    assert [o["kind"] for o in setup["orders"]] == ["retroceso"]
    assert setup["weeks_ago"] == 2


def test_r_e2_sin_volumen_no_hay_compra():
    setup, reason, hubo = strategy.check_entry(analyzed(BREAKOUT), CFG)
    assert setup is None and hubo and "sin volumen" in reason


def test_r_e2_sin_ruptura_no_hay_compra():
    setup, reason, hubo = strategy.check_entry(analyzed(STAGE2_SETUP), CFG)
    assert setup is None and not hubo and "sin ruptura" in reason


def test_r_e2_ruptura_fallida():
    closes = STAGE2_SETUP + [104, 96.5]
    setup, reason, _ = strategy.check_entry(analyzed(closes, spike(closes, 1)), CFG)
    assert setup is None and "fallida" in reason


def test_r_e3_lejos_del_nivel_roto_tambien_compra_en_confirmacion():
    closes = STAGE2_SETUP + [110]
    setup, reason, _ = strategy.check_entry(analyzed(closes, spike(closes)), CFG)
    assert setup and [o["kind"] for o in setup["orders"]] == ["confirmación", "retroceso"]


def test_r_e1_no_compra_fuera_de_fase_2():
    for closes in (STAGE3, STAGE4):
        setup, reason, _ = strategy.check_entry(analyzed(closes), CFG)
        assert setup is None and "Fase 2" in reason


def test_r_e4_resistencia_superior_cercana():
    closes = OVERHEAD + [104]
    setup, reason, _ = strategy.check_entry(analyzed(closes, spike(closes)), CFG)
    assert setup is None and "resistencia superior" in reason


def test_r_e4_resistencia_superior_con_margen_suficiente():
    closes = [130] * 30 + ramp(130, 75, 20) + OVERHEAD[50:] + [104]
    setup, reason, _ = strategy.check_entry(analyzed(closes, spike(closes)), CFG)
    assert setup, reason
    assert setup["room_pct"] >= 12 and "siguiente resistencia" in reason


def test_r_e1_lejos_de_la_media_tambien_compra_con_stop_bajo_la_mm30():
    closes = [50] * 60 + ramp(50, 100, 16) + [100, 97, 95, 96, 98, 104]
    w = analyzed(closes, spike(closes))
    setup, reason, _ = strategy.check_entry(w, CFG)
    assert setup, reason
    sma = float(w["sma"].iloc[-1])
    assert setup["stop"] < sma and setup["risk_pct"] > 15          # sin tope de distancia (R-E4)
    lejos = strategy.position_size(100_000, setup["entry"], setup["stop"], CFG, 2)
    cerca = strategy.position_size(100_000, setup["entry"], setup["entry"] * 0.95, CFG, 2)
    assert 0 < lejos < cerca                                        # stop lejano: menos títulos


def test_r_s1_stop_bajo_la_media_y_bajo_el_pivote_de_origen():
    w = analyzed(BREAKOUT, spike(BREAKOUT))
    setup, _, _ = strategy.check_entry(w, CFG)
    sma = float(w["sma"].iloc[-1])
    assert setup["pivot"] == round(95 * 0.99, 2)                    # último mínimo antes de romper
    assert setup["stop"] == round(min(setup["pivot"], sma) * 0.99, 2) and setup["stop"] < sma


def test_r_u4_basta_con_30_semanas_de_historico():
    closes = [50, 51, 50, 49, 50, 51, 50, 49, 50, 51] + ramp(52, 95, 22) + [95, 92, 90, 93, 95, 94, 101]
    w = analyzed(closes, spike(closes))
    assert len(w) < 52 and w["mrs"].iloc[-1] > 0
    setup, reason, _ = strategy.check_entry(w, CFG)
    assert setup, reason


def test_r_e5_tamano_por_riesgo_y_peso_maximo():
    assert strategy.position_size(100_000, 100, 90, CFG, 2) == 100     # 1 % / 10 $
    assert strategy.position_size(100_000, 100, 99, CFG, 2) == 100     # tope del 10 %
    assert strategy.position_size(100_000, 100, 90, CFG, 3) == 50      # R-E4


def test_r_d5_salida_en_fase_4():
    w = analyzed(STAGE4)
    assert strategy.manage(w, pos(w, stop=50), CFG)["action"] == "exit"


def test_r_d1_y_r_d4_reduccion_unica_en_fase_3():
    w = analyzed(STAGE3)
    d = strategy.manage(w, pos(w, stop=50, flags=[]), CFG)
    assert d["action"] == "reduce" and d["fraction"] == 0.5 and "stage3" in d["flags"]
    again = strategy.manage(w, {"stop": d["stop"], "entry_date": "2026-01-01", "flags": d["flags"]}, CFG)
    assert again["action"] == "hold"


def test_r_d2_fuerza_relativa_negativa():
    w = analyzed(STAGE2_SETUP).copy()
    w.loc[w.index[-2:], "mrs"] = -1.0
    d = strategy.manage(w, pos(w, stop=80, flags=[]), CFG)
    assert d["action"] == "reduce" and d["fraction"] == 0.25


def test_r_s3_y_r_s4_el_stop_sube_y_nunca_baja():
    closes = STAGE2_SETUP + ramp(103, 130, 12) + [124, 121, 126, 131, 134]
    w = analyzed(closes)
    d = strategy.manage(w, pos(w, stop=85, flags=[], weeks_ago=17), CFG)
    assert d["stop"] > 85 and d["stop"] < w["close"].iloc[-1]
    alto = strategy.manage(w, pos(w, stop=125, flags=[], weeks_ago=17), CFG)
    assert alto["stop"] == 125


def test_r_w5_analisis_de_la_posicion():
    hoy = "2026-11-21"
    w = analyzed(STAGE2_SETUP)
    quieta = strategy.describe(w, strategy.manage(w, pos(w, stop=93, flags=[]), CFG), 93, CFG, hoy)
    assert quieta.startswith("Sigue en Fase 2") and "no ha dado ninguna señal" in quieta
    assert "el stop sigue en 93,00 $" in quieta and quieta.endswith("Revisada el 21/11/2026.")

    w = analyzed(STAGE2_SETUP + ramp(103, 130, 12) + [124, 121, 126, 131, 134])
    sube = strategy.describe(w, strategy.manage(w, pos(w, stop=85, weeks_ago=17), CFG), 85, CFG, hoy)
    assert "se ha subido el stop de 85,00 $ a " in sube

    w = analyzed(STAGE3)
    floja = strategy.describe(w, strategy.manage(w, pos(w, stop=50), CFG), 50, CFG, hoy)
    assert floja.startswith("Ha entrado en Fase 3") and "se vende el 50 %" in floja and "Fase 4" in floja

    w = analyzed(STAGE4)
    fuera = strategy.describe(w, strategy.manage(w, pos(w, stop=50), CFG), 50, CFG, hoy)
    assert "Se vende toda la posición" in fuera and "vigila" not in fuera


def test_prueba_compra_anticipada_orden_y_revision():
    pre = strategy.pre_breakout(analyzed(STAGE2_SETUP), CFG, True)
    assert pre and pre["stop"] < pre["trigger"] and pre["trigger"] > STAGE2_SETUP[-1]
    con_volumen = analyzed(BREAKOUT, spike(BREAKOUT))
    sin_volumen = analyzed(BREAKOUT)
    assert strategy.confirmation(con_volumen, CFG, pre["level"], True)[0]
    ok, why = strategy.confirmation(sin_volumen, CFG, pre["level"], True)
    assert not ok and "volumen" in why
    assert strategy.confirmation(sin_volumen, CFG, pre["level"], False)[0]


def test_v1_una_sola_compra_con_tamano_completo_y_fuerza_relativa_minima():
    w = analyzed(BREAKOUT, spike(BREAKOUT))
    setup, reason, _ = strategy.check_entry(w, LIVE)
    assert setup, reason
    assert [o["kind"] for o in setup["orders"]] == ["confirmación"]
    exigente = {**LIVE, "entry": {**LIVE["entry"], "min_mrs": 1e6}}
    setup, reason, _ = strategy.check_entry(w, exigente)
    assert setup is None and "fuerza relativa" in reason


def test_prueba_orden_en_el_nivel_que_deja_la_fuerza_relativa_positiva():
    w = analyzed(STAGE2_SETUP)
    pre = strategy.pre_breakout(w, CFG, "nivel")
    assert pre and pre["mrs_est"] > 0 and pre["dist_pct"] > 0 and pre["stop"] < pre["trigger"]
    debil = w.copy()
    debil.loc[debil.index[-1], "mrs"] = -60.0   # ni rompiendo la resistencia quedaría con fuerza positiva
    assert strategy.pre_breakout(debil, CFG, "nivel") is None
    floja = w.copy()
    floja.loc[floja.index[-1], "mrs"] = -(pre["dist_pct"] / 2)   # hoy negativa; con la ruptura pasaría a positiva
    assert strategy.pre_breakout(floja, CFG, "nivel")["mrs_est"] > 0
    assert strategy.confirmation(analyzed(BREAKOUT), CFG, pre["level"], "fuerza")[0]


def test_prueba_doble_techo_tras_ruptura_fallida_de_la_media():
    import numpy as np
    import pandas as pd
    n = 60
    close = np.r_[np.full(40, 90.0), [101, 104, 108, 106, 103], [97, 95, 96, 98, 99], np.full(10, 99.0)]
    w = pd.DataFrame({"close": close, "high": close * 1.01, "low": close * 0.99, "open": close,
                      "sma": np.full(n, 100.0), "mrs": np.full(n, -4.0), "stage": 1, "slope": 0.0, "atr": 3.0,
                      "volume": 1e6, "vol_ratio": 1.0}, index=pd.date_range("2024-01-05", periods=n, freq="W-FRI"))
    pre = strategy.double_top(w, CFG)
    assert pre and abs(pre["level"] - 108 * 1.01) < 1e-6 and pre["trigger"] > pre["level"] > 99
    assert pre["rs_max"] <= 0 and pre["mrs_est"] > 0 and pre["run_weeks"] == 5 and pre["stop"] < 100
    fuerte = w.copy()
    fuerte.iloc[42, fuerte.columns.get_loc("mrs")] = 3.0     # la ruptura fallida sí tuvo fuerza positiva
    assert strategy.double_top(fuerte, CFG) is None and strategy.double_top(fuerte, CFG, False)
    hundida = w.copy()
    hundida["mrs"] = -30.0                                    # ni superando el techo quedaría con fuerza positiva
    assert strategy.double_top(hundida, CFG) is None
    superado = w.copy()
    superado.iloc[-3, superado.columns.get_loc("high")] = 112.0   # el techo ya se superó después
    assert strategy.double_top(superado, CFG) is None
    assert strategy.double_top(w.iloc[:44], CFG) is None      # aún no ha cerrado bajo la media
