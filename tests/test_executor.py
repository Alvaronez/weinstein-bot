import copy

from bot import executor
from bot.broker import DryRun, SimBroker

from .helpers import (BREAKOUT, CFG, LIVE, OVERHEAD, PULLBACK, STAGE2_SETUP, STAGE3, STAGE4, analyzed,
                      ramp, spike)

TODAY = "2026-11-21"


def empty_state():
    return {"positions": {}, "pending": {}}


def position(sym, qty=100, price=100.0):
    return {"symbol": sym, "qty": float(qty), "avg_entry_price": 90.0, "current_price": price}


def universe():
    over = OVERHEAD + [104]
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(BREAKOUT, spike(BREAKOUT)),
            "BBB": analyzed(over, spike(over)), "CCC": analyzed(STAGE4),
            "DDD": analyzed(BREAKOUT), "SAP.DE": analyzed(BREAKOUT, spike(BREAKOUT))}
    markets = {"AAA": "US", "BBB": "US", "CCC": "US", "DDD": "US", "SAP.DE": "EU"}
    return data, markets


def test_dos_compras_con_stop_asociado_y_descartes_con_motivo():
    broker, state = SimBroker(), empty_state()
    data, markets = universe()
    out = executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    buys = [o for o in broker.orders if o["side"] == "buy"]
    assert [(o["symbol"], o["type"], o["limit_price"]) for o in buys] == [
        ("AAA", "limit", 105.04), ("AAA", "limit", 102.01)]             # R-E3
    assert buys[0]["qty"] == buys[1]["qty"] and buys[0]["time_in_force"] == "gtc"
    assert len([o for o in broker.orders if o["status"] == "held" and o["type"] == "stop"]) == 2
    assert state["pending"]["AAA"]["qtys"] == [buys[0]["qty"]] * 2
    motivos = {r["symbol"]: r["reason"] for r in out["rejected"]}       # R-E8
    assert "resistencia superior" in motivos["BBB"] and "sin volumen" in motivos["DDD"]
    assert [s["symbol"] for s in out["europe_signals"]] == ["SAP.DE"]   # R-U3
    assert all(o["symbol"] != "SAP.DE" for o in broker.orders)


def test_r_e6_a_una_posicion_abierta_solo_se_le_anade_el_retroceso_una_vez():
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(PULLBACK, spike(PULLBACK, 2))}
    broker = SimBroker(positions=[position("AAA", 40, 103.0)])
    state = {"positions": {"AAA": {"stop": 91.0, "entry_date": "2026-11-09", "flags": [],
                                   "tranches": 1, "qty": 40.0}}, "pending": {}}
    executor.weekly_cycle(broker, data, {"AAA": "US"}, CFG, state, TODAY)
    buys = [o for o in broker.orders if o["side"] == "buy"]
    assert [(o["type"], o["limit_price"]) for o in buys] == [("limit", 102.01)]
    # la segunda compra se ejecuta: el guardián unifica el stop y ya no se añade más
    broker.orders.clear()
    broker._positions[0]["qty"] = 40.0 + buys[0]["qty"]
    executor.guard_cycle(broker, CFG, state, "2026-11-24")
    (stop,) = broker.orders
    assert stop["type"] == "stop" and stop["qty"] == 40.0 + buys[0]["qty"]
    assert state["positions"]["AAA"]["tranches"] == 2
    executor.weekly_cycle(broker, data, {"AAA": "US"}, CFG, state, "2026-11-28")
    assert not [o for o in broker.orders if o["side"] == "buy"]


def test_r_e7_las_entradas_pendientes_se_renuevan_sin_duplicarse():
    broker, state = SimBroker(), empty_state()
    data, markets = universe()
    executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    assert len([o for o in broker.orders if o["side"] == "buy"]) == 2


def test_r_e3e_mercado_en_fase_4_no_abre_posiciones():
    broker, state = SimBroker(), empty_state()
    data, markets = universe()
    data["SPY"] = analyzed(STAGE4)
    out = executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    assert not broker.orders
    assert any("Fase 4" in r["reason"] for r in out["rejected"])


def test_r_e5_sin_apalancamiento():
    broker, state = SimBroker(equity=100_000, cash=5_000), empty_state()
    data, markets = universe()
    out = executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    assert not broker.orders
    assert any(r["reason"] == "liquidez insuficiente" for r in out["rejected"])


def test_r_s5_guardian_pone_el_stop_si_alpaca_rechaza_oto():
    broker, state = SimBroker(reject_oto=True), empty_state()
    data, markets = universe()
    executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    assert [o["side"] for o in broker.orders] == ["buy", "buy"]
    stop = state["pending"]["AAA"]["stop"]
    # la compra se ejecuta entre semana
    broker.orders.clear()
    broker._positions.append(position("AAA", 50, 103.0))
    executor.guard_cycle(broker, CFG, state, "2026-11-24")
    (o,) = broker.orders
    assert (o["side"], o["type"], o["qty"], o["stop_price"]) == ("sell", "stop", 50.0, stop)
    assert state["positions"]["AAA"]["entry_date"] == "2026-11-24" and not state["pending"]
    executor.guard_cycle(broker, CFG, state, "2026-11-25")              # idempotente
    assert len(broker.orders) == 1


def test_r_d5_salida_total_en_fase_4():
    broker = SimBroker(positions=[position("CCC", 100, 60.0)])
    state = {"positions": {"CCC": {"stop": 50.0, "entry_date": "2026-01-02", "flags": []}},
             "pending": {}}
    broker.submit({"symbol": "CCC", "qty": "100", "side": "sell", "type": "stop",
                   "stop_price": "50", "time_in_force": "gtc"})
    data, markets = universe()
    out = executor.weekly_cycle(broker, data, markets, CFG, state, TODAY)
    sells = [o for o in broker.orders if o["symbol"] == "CCC"]
    assert [(o["type"], o["qty"]) for o in sells] == [("market", 100.0)]
    assert out["decisions"][0]["action"] == "Salida total"


def test_r_d1_y_r_d6_reduccion_y_stop_por_el_resto():
    broker = SimBroker(positions=[position("DDD", 100, 100.0)])
    state = {"positions": {"DDD": {"stop": 60.0, "entry_date": "2026-01-02", "flags": []}},
             "pending": {}}
    broker.submit({"symbol": "DDD", "qty": "100", "side": "sell", "type": "stop",
                   "stop_price": "60", "time_in_force": "gtc"})
    data = {"SPY": analyzed(STAGE2_SETUP), "DDD": analyzed(STAGE3)}
    executor.weekly_cycle(broker, data, {}, CFG, state, TODAY)
    got = sorted((o["type"], o["qty"]) for o in broker.orders)
    assert got == [("market", 50.0), ("stop", 50.0)]
    stop = next(o for o in broker.orders if o["type"] == "stop")
    assert stop["stop_price"] >= 60.0                                   # R-S4
    assert "stage3" in state["positions"]["DDD"]["flags"]


def test_r_s2_stop_de_seguimiento_se_recoloca():
    closes = STAGE2_SETUP + ramp(103, 130, 12) + [124, 121, 126, 131, 134]
    broker = SimBroker(positions=[position("EEE", 80, 134.0)])
    state = {"positions": {"EEE": {"stop": 85.0, "entry_date": "2026-07-31", "flags": []}},
             "pending": {}}
    broker.submit({"symbol": "EEE", "qty": "80", "side": "sell", "type": "stop",
                   "stop_price": "85", "time_in_force": "gtc"})
    data = {"SPY": analyzed(STAGE2_SETUP), "EEE": analyzed(closes)}
    executor.weekly_cycle(broker, data, {}, CFG, state, TODAY)
    (o,) = broker.orders
    assert o["type"] == "stop" and o["qty"] == 80.0 and 85 < o["stop_price"] < 134
    assert state["positions"]["EEE"]["stop"] == o["stop_price"]


def test_r_x2_dry_run_no_envia_nada():
    inner = SimBroker()
    data, markets = universe()
    executor.weekly_cycle(DryRun(inner), data, markets, CFG, empty_state(), TODAY)
    assert not inner.orders


def test_r_x4_un_error_no_detiene_el_ciclo():
    broker = SimBroker(positions=[position("ZZZ"), position("DDD")])
    state = empty_state()
    data = {"SPY": analyzed(STAGE2_SETUP), "ZZZ": analyzed(STAGE2_SETUP).drop(columns=["low"]),
            "DDD": analyzed(STAGE2_SETUP)}
    out = executor.weekly_cycle(broker, data, {}, CFG, state, TODAY)
    actions = {d["symbol"]: d["action"] for d in out["decisions"]}
    assert actions == {"ZZZ": "Error", "DDD": "Mantener"}


def test_v1_una_sola_compra_con_el_tamano_completo():
    broker, state = SimBroker(), empty_state()
    data, markets = universe()
    executor.weekly_cycle(broker, data, markets, LIVE, state, TODAY)
    buys = [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"]
    assert [(o["symbol"], o["limit_price"]) for o in buys] == [("AAA", 105.04)]
    base, state2 = SimBroker(), empty_state()
    executor.weekly_cycle(base, data, markets, CFG, state2, TODAY)
    mitad = next(o for o in base.orders if o["side"] == "buy")["qty"]
    assert float(buys[0]["qty"]) >= 2 * float(mitad)


def test_v2_el_guardian_cancela_las_compras_sobrantes_cuando_la_cartera_se_llena():
    cfg = copy.deepcopy(LIVE)
    cfg["risk"]["max_positions"], cfg["risk"]["overbook"] = 1, 2
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(BREAKOUT, spike(BREAKOUT)),
            "EEE": analyzed(BREAKOUT, spike(BREAKOUT))}
    broker, state = SimBroker(), empty_state()
    executor.weekly_cycle(broker, data, {"AAA": "US", "EEE": "US"}, cfg, state, TODAY)
    buys = [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"]
    assert sorted(o["symbol"] for o in buys) == ["AAA", "EEE"]          # un hueco, dos órdenes
    first = min(state["pending"], key=lambda s: state["pending"][s]["rank"])
    other = "EEE" if first == "AAA" else "AAA"
    broker.orders[:] = [o for o in broker.orders if o["symbol"] != first]   # la primera se ejecuta
    broker._positions.append(position(first, 10, 105.0))
    log = executor.guard_cycle(broker, cfg, state, "2026-11-24")
    assert not [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"]
    assert other not in state["pending"] and any("cancelada" in x for x in log)


PARK = copy.deepcopy(LIVE)        # la función existe y está desactivada por defecto
PARK["idle"]["fraction"] = 1.0


def test_v2_la_liquidez_libre_se_aparca_en_el_indice():
    broker, state = SimBroker(), empty_state()
    data, markets = universe()
    out = executor.weekly_cycle(broker, data, markets, PARK, state, TODAY)
    compra = next(o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit")
    indice = next(o for o in broker.orders if o["symbol"] == "SPY")
    precio = float(data["SPY"]["close"].iloc[-1])
    libre = 100_000 - float(compra["qty"]) * compra["limit_price"]
    assert (indice["side"], indice["type"]) == ("buy", "market")
    assert 0.9 * libre < float(indice["qty"]) * precio <= libre          # casi toda la liquidez, nunca más
    assert any("Aparcar liquidez" in o["kind"] for o in out["week_orders"])


def test_v2_se_vende_indice_para_pagar_las_compras_y_no_se_gestiona_como_posicion():
    data, markets = universe()
    precio = float(data["SPY"]["close"].iloc[-1])
    broker = SimBroker(equity=100_000.0, cash=0.0, positions=[position("SPY", 1000, precio)])
    state = empty_state()
    executor.weekly_cycle(broker, data, markets, PARK, state, TODAY)
    compra = next(o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit")
    venta = next(o for o in broker.orders if o["symbol"] == "SPY")
    assert (venta["side"], venta["type"]) == ("sell", "market")
    assert float(venta["qty"]) * precio >= float(compra["qty"]) * compra["limit_price"]
    assert "SPY" not in state["positions"]
    # el guardián no le pone stop al índice
    broker.orders.clear()
    executor.guard_cycle(broker, PARK, state, "2026-11-24")
    assert not [o for o in broker.orders if o["symbol"] == "SPY"]


def test_v2_el_guardian_vende_indice_si_la_liquidez_queda_en_negativo():
    broker = SimBroker(equity=100_000.0, cash=-5_000.0, positions=[position("SPY", 1000, 100.0)])
    log = executor.guard_cycle(broker, PARK, empty_state(), "2026-11-24")
    (venta,) = [o for o in broker.orders if o["symbol"] == "SPY"]
    assert venta["side"] == "sell" and 50 <= float(venta["qty"]) <= 52 and any("índice" in x for x in log)


def test_v3_ampliacion_solo_con_nueva_ruptura_y_stop_sobre_el_precio_de_compra():
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(BREAKOUT, spike(BREAKOUT))}
    base = {"entry_date": "2026-06-05", "flags": [], "tranches": 2, "qty": 20.0, "qty0": 20.0, "adds": 0,
            "zone": 80.0}

    def ciclo(stop, avg=85.0, **extra):
        broker = SimBroker(positions=[{"symbol": "AAA", "qty": 20.0, "avg_entry_price": avg,
                                        "current_price": 104.0}])
        state = {"positions": {"AAA": {**base, "stop": stop, **extra}}, "pending": {}}
        out = executor.weekly_cycle(broker, data, {"AAA": "US"}, LIVE, state, TODAY)
        return [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"], state, out

    buys, state, out = ciclo(90.0)                       # stop por encima del precio de compra: se amplía
    assert len(buys) == 1 and float(buys[0]["qty"]) <= 20 and buys[0]["limit_price"] == 105.04
    assert state["positions"]["AAA"]["pending_add"]["zone"] > 80
    assert any("Ampliar" in o["kind"] for o in out["week_orders"])
    assert not ciclo(90.0, avg=103.0)[0]                 # stop por debajo del precio de compra: no
    assert not ciclo(90.0, adds=2)[0]                    # ya se amplió dos veces: no
    assert not ciclo(90.0, zone=101.0)[0]                # la misma ruptura de la compra original: no
    # al ejecutarse, cuenta como ampliación y la nueva ruptura pasa a ser la referencia
    st = {**base, "stop": 90.0, "pending_add": {"zone": 100.0, "qty": 10}}
    executor.sync_fills([{"symbol": "AAA", "qty": 30.0, "avg_entry_price": 91.0, "current_price": 104.0}],
                        {"positions": {"AAA": st}, "pending": {}}, TODAY)
    assert st["adds"] == 1 and st["zone"] == 100.0 and "pending_add" not in st


def test_v4_ampliacion_por_avance_segun_el_rango_medio_semanal():
    cfg = copy.deepcopy(LIVE)
    cfg["entry"]["scale"] = "tortuga"
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(BREAKOUT, spike(BREAKOUT))}
    base = {"entry_date": "2026-06-05", "flags": [], "tranches": 2, "qty": 20.0, "qty0": 20.0, "adds": 0,
            "zone": 101.0, "stop": 78.0, "e0": 85.0, "atr0": 5.0, "full": 20, "steps": 0}

    def ciclo(conf=cfg, **extra):
        broker = SimBroker(positions=[{"symbol": "AAA", "qty": 20.0, "avg_entry_price": 85.0,
                                        "current_price": 104.0}])
        state = {"positions": {"AAA": {**base, **extra}}, "pending": {}}
        out = executor.weekly_cycle(broker, data, {"AAA": "US"}, conf, state, TODAY)
        return [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"], state, out

    buys, state, out = ciclo()                 # cierre 104 ≥ 85 + 5: media posición más
    assert len(buys) == 1 and float(buys[0]["qty"]) == 10 and buys[0]["limit_price"] == 105.04
    assert state["positions"]["AAA"]["pending_add"]["step"]
    assert any("Ampliar" in o["kind"] for o in out["week_orders"])
    assert len(ciclo(steps=1)[0]) == 1         # segundo escalón: 104 ≥ 85 + 2 × 5
    assert not ciclo(steps=2)[0]               # ya se amplió dos veces
    assert not ciclo(atr0=25.0)[0]             # el precio aún no ha avanzado un rango medio
    off = copy.deepcopy(cfg)
    off["entry"]["scale"] = ""
    assert not ciclo(off)[0]                   # regla desactivada: no se amplía
    # al ejecutarse cuenta como escalón, no como ampliación por nueva ruptura
    st = {**base, "pending_add": {"step": True, "zone": 101.0, "qty": 10}}
    executor.sync_fills([{"symbol": "AAA", "qty": 30.0, "avg_entry_price": 91.0, "current_price": 104.0}],
                        {"positions": {"AAA": st}, "pending": {}}, TODAY)
    assert st["steps"] == 1 and st["adds"] == 0 and "pending_add" not in st


def test_v4_mas_riesgo_a_las_senales_con_mas_fuerza_relativa():
    cfg = copy.deepcopy(LIVE)
    cfg["risk"]["risk_per_trade"] = 0.01
    cfg["risk"]["strength"] = {"weak_mrs": 10, "weak_mult": 0.6, "strong_mrs": 25, "strong_mult": 1.5}
    size = lambda mrs: executor.strategy.position_size(100_000, 100.0, 80.0, cfg, 2, mrs)
    assert (size(None), size(5), size(15), size(30)) == (50, 30, 50, 75)
    assert executor.strategy.position_size(100_000, 100.0, 95.0, cfg, 2, 30) == 100   # nunca más del 10 % en un valor
    del cfg["risk"]["strength"]
    assert size(30) == 50


def _rotacion(enabled=True, price=95.0, entry="2026-10-01", min_mrs=0, closes=None, ago=0, positions=1, cash=None):
    cfg = copy.deepcopy(LIVE)
    cfg["risk"]["max_positions"], cfg["risk"]["overbook"] = positions, 0
    cfg["rotation"] = {"enabled": enabled, "min_signal_mrs": min_mrs, "min_weeks": 4, "max_per_week": 2}
    closes = closes or BREAKOUT
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(closes, spike(closes, ago))}
    broker = SimBroker(cash=cash, positions=[{"symbol": "BBB", "qty": 200.0, "avg_entry_price": 100.0,
                                              "current_price": price}])
    state = {"positions": {"BBB": {"entry_date": entry, "flags": [], "tranches": 2, "qty": 200.0, "qty0": 200.0,
                                   "adds": 0, "zone": None, "stop": 80.0}}, "pending": {}}
    out = executor.weekly_cycle(broker, data, {"AAA": "US"}, cfg, state, TODAY)
    buys = [o for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"]
    sells = [o for o in broker.orders if o["side"] == "sell" and o["type"] == "market"]
    return cfg, broker, state, out, buys, sells


def test_r_e8_rotacion_con_liquidez_se_compra_primero_y_la_debil_se_vende_al_ejecutarse_la_compra():
    cfg, broker, state, out, buys, sells = _rotacion()
    assert [o["symbol"] for o in buys] == ["AAA"] and not sells         # cartera llena: se compra con la liquidez libre
    assert state["rotation"] == {"pairs": [{"in": "AAA", "out": "BBB"}]}
    kinds = {o["symbol"]: o for o in out["week_orders"]}
    assert kinds["BBB"]["kind"] == "Venta por rotación, solo si se ejecuta la compra de AAA"
    assert kinds["AAA"]["reason"].startswith("Rotación: se compra con la liquidez libre")

    log = executor.guard_cycle(broker, cfg, state, "2026-11-23")        # la compra sigue pendiente: no se toca nada
    assert [o["symbol"] for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"] == ["AAA"]
    assert not [o for o in broker.orders if o["side"] == "sell" and o["type"] == "market"]
    assert not any("cancelada" in x for x in log)

    broker.orders[:] = [o for o in broker.orders if o["symbol"] != "AAA"]     # la compra de AAA se ejecuta
    broker._positions.append(position("AAA", 10, 105.0))
    log = executor.guard_cycle(broker, cfg, state, "2026-11-24")
    sells = [o for o in broker.orders if o["side"] == "sell" and o["type"] == "market"]
    assert [o["symbol"] for o in sells] == ["BBB"] and "-rot-" in sells[0]["client_order_id"]
    assert state["rotation"] == {} and any("venta por rotación" in x for x in log)
    assert not [o for o in broker.orders if o["symbol"] == "BBB" and o["type"] == "stop"]   # su stop se retira
    executor.guard_cycle(broker, cfg, state, "2026-11-25")              # no se vende dos veces
    assert len([o for o in broker.orders if o["side"] == "sell" and o["type"] == "market"]) == 1

    for kw in ({"enabled": False}, {"price": 105.0}, {"entry": "2026-11-10"}, {"min_mrs": 999}):
        _, _, _, out2, buys2, sells2 = _rotacion(**kw)                  # desactivada · va ganando · reciente · señal débil
        assert not buys2 and not sells2
        assert any("cartera completa" in r["reason"] for r in out2["rejected"])
    # con liquidez, también una compra en retroceso puede rotar: si no se ejecuta, no se vende nada
    _, _, state3, _, buys3, sells3 = _rotacion(closes=PULLBACK, ago=2)
    assert len(buys3) == 1 and not sells3 and state3["rotation"]["pairs"][0]["out"] == "BBB"


def test_r_e8_rotacion_sin_liquidez_el_fin_de_semana_se_ordena_vender_el_lunes_y_comprar():
    cfg, broker, state, out, buys, sells = _rotacion(cash=0.0)
    assert [o["symbol"] for o in buys] == ["AAA"]                       # compra limitada de la señal nueva
    assert [o["symbol"] for o in sells] == ["BBB"] and "-rot-" in sells[0]["client_order_id"]   # venta a mercado
    assert sells[0]["qty"] == 200.0 and state["rotation"] == {}
    assert not [o for o in broker.orders if o["symbol"] == "BBB" and o["type"] == "stop"]
    kinds = {o["symbol"]: o for o in out["week_orders"]}
    assert kinds["BBB"]["kind"].startswith("Venta por rotación (a mercado") and "hace hueco a AAA" in kinds["BBB"]["reason"]
    assert kinds["AAA"]["reason"].startswith("Rotación: ocupa el hueco de BBB")
    log = executor.guard_cycle(broker, cfg, state, "2026-11-22")        # el guardián no cancela la compra
    assert [o["symbol"] for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"] == ["AAA"]
    assert any("venta pendiente" in x for x in log) and not any("cancelada" in x for x in log)
    # sin liquidez, una compra en retroceso no desplaza a nadie
    _, _, _, _, buys3, sells3 = _rotacion(closes=PULLBACK, ago=2, cash=0.0)
    assert not buys3 and not sells3


def test_r_e8_si_la_compra_se_ejecuto_y_la_venta_quedo_pendiente_se_ordena_el_fin_de_semana():
    cfg = copy.deepcopy(LIVE)
    data = {"SPY": analyzed(STAGE2_SETUP)}
    broker = SimBroker(positions=[position("AAA", 10, 105.0), position("BBB", 10, 85.0)])
    st = {"entry_date": "2026-10-01", "flags": [], "tranches": 2, "qty": 10.0, "qty0": 10.0, "adds": 0,
          "zone": None, "stop": 80.0}
    state = {"positions": {"AAA": dict(st), "BBB": dict(st)}, "pending": {},
             "rotation": {"pairs": [{"in": "AAA", "out": "BBB"}]}}
    out = executor.weekly_cycle(broker, data, {}, cfg, state, TODAY)
    sells = [o for o in broker.orders if o["side"] == "sell" and o["type"] == "market"]
    assert [o["symbol"] for o in sells] == ["BBB"] and state["rotation"] == {}
    assert any(o["symbol"] == "BBB" and o["kind"].startswith("Venta por rotación") for o in out["week_orders"])


def test_r_u5_tope_de_posiciones_a_la_vez_de_un_mismo_grupo():
    def ciclo(cap):
        cfg = copy.deepcopy(LIVE)
        cfg["universe"]["max_open"] = {"adr_china": cap}
        data = {"SPY": analyzed(STAGE2_SETUP), "JD": analyzed(BREAKOUT, spike(BREAKOUT)),
                "NIO": analyzed(BREAKOUT, spike(BREAKOUT))}
        broker = SimBroker(positions=[position("BABA", 10, 95.0)])
        state = {"positions": {"BABA": {"entry_date": "2026-11-10", "flags": [], "tranches": 2, "qty": 10.0,
                                        "qty0": 10.0, "adds": 0, "zone": None, "stop": 80.0}}, "pending": {}}
        out = executor.weekly_cycle(broker, data, {"JD": "US", "NIO": "US"}, cfg, state, TODAY)
        return [o["symbol"] for o in broker.orders if o["side"] == "buy" and o["type"] == "limit"], out

    buys, out = ciclo(1)                       # ya hay una china en cartera: ninguna más
    assert not buys and sum("tope de 1 posiciones" in r["reason"] for r in out["rejected"]) == 2
    buys, out = ciclo(2)                       # cabe una más: la segunda orden de la semana ya no
    assert len(buys) == 1 and any("tope de 2 posiciones" in r["reason"] for r in out["rejected"])
    assert len(ciclo(3)[0]) == 2
