"""Segundo sistema: rotación por fuerza (R-M)."""
import numpy as np
import pandas as pd

from bot import fuerza

P = fuerza.params({})


def weeks(n):
    return pd.date_range("2024-01-05", periods=n, freq="W-FRI")


def test_r_m3_filtro_de_mercado_con_banda():
    base = [100.0] * 60
    f = lambda extra: fuerza.regime(pd.Series(base + extra, index=weeks(60 + len(extra))), P)
    assert f([])["risk_on"] is True
    assert f([99.0])["risk_on"] is True                    # dentro de la banda: sigue abierto
    assert f([97.0])["risk_on"] is False                   # más de un 2 % por debajo: se cierra
    assert f([97.0, 101.0])["risk_on"] is False            # vuelve sobre la media, pero no un 2 %: sigue cerrado
    m = f([97.0, 101.0, 103.0])
    assert m["risk_on"] is True and m["dist_pct"] > 2 and m["opens_above"] > m["sma"] > m["closes_below"]


def test_r_m2_clasificacion_por_fuerza():
    n = 60
    idx = weeks(n)
    up = lambda r: 100 * (1 + r) ** np.arange(n)
    closes = pd.DataFrame({"AAA": up(0.02), "BBB": up(0.01), "CCC": up(-0.005), "DDD": up(0.0)}, index=idx)
    closes["EEE"] = up(0.0)
    closes.loc[idx[-3]:, "EEE"] = 300.0                    # subida de las 4 últimas semanas: no cuenta (y es un salto)
    closes["FFF"] = up(0.015)
    closes.loc[idx[-4]:, "FFF"] *= 0.7                     # fuerte en 26 semanas, pero hoy bajo su media
    closes["CORTA"] = np.nan
    closes.loc[idx[-10]:, "CORTA"] = 50.0                  # sin historia suficiente
    rank = fuerza.ranking(closes, list(closes.columns) + ["NOEXISTE"], P)
    assert [r["symbol"] for r in rank] == ["AAA", "FFF", "BBB", "DDD", "CCC"]
    assert [r["rank"] for r in rank] == [1, 2, 3, 4, 5]
    assert rank[0]["score"] == round((1.02 ** 26 - 1) * 100, 1) and rank[0]["above"]
    assert not rank[1]["above"] and not rank[4]["above"]


def _rank(n=100, **over):
    rows = [{"symbol": f"S{k:03d}", "rank": k, "score": 100.0 - k, "above": True, "over_sma_pct": 5.0}
            for k in range(1, n + 1)]
    for r in rows:
        r.update(over.get(r["symbol"], {}))
    return rows


def _pos(qty, px, date="2026-01-05"):
    return {"qty": qty, "entry_px": px, "entry_date": date, "ref_px": px, "ref_date": date}


def test_r_m4_r_m5_compras_ventas_y_recortes():
    st = fuerza.new_state("2026-01-02", P)
    st["cash"] = 65000.0
    st["positions"] = {"S005": _pos(50, 100.0),            # sigue fuerte: se queda
                       "S040": _pos(100, 100.0),           # fuera del tercio más fuerte: se vende
                       "S020": _pos(120, 100.0),           # pesa un 12 %: se recorta al 7,5 %
                       "FUERA": _pos(80, 100.0)}           # ya no está en la lista: se vende
    prices = {r["symbol"]: 100.0 for r in _rank()} | {"FUERA": 100.0}
    rank = _rank(S002={"above": False})
    orders = fuerza.decide(st, rank, True, prices, P)
    by = {o["symbol"]: o for o in orders}
    assert by["S040"]["kind"] == "venta" and by["S040"]["qty"] == 100 and "puesto 40 de 100" in by["S040"]["reason"]
    assert by["FUERA"]["kind"] == "venta"
    assert by["S020"]["kind"] == "recorte" and abs(by["S020"]["qty"] - 120 * (1 - 0.075 / 0.12)) < 1e-6
    assert "S005" not in by and "S002" not in by           # la que ya está y la que cotiza bajo su media
    buys = [o for o in orders if o["kind"] == "compra"]
    assert [o["symbol"] for o in buys][:3] == ["S001", "S003", "S004"]
    assert all(o["symbol"] <= "S010" for o in buys)        # solo el 10 % más fuerte
    assert all(o["value"] == 5000.0 for o in buys)         # un 5 % del patrimonio (100.000 $) cada una
    kinds = [o["kind"] for o in orders]
    assert "compra" not in kinds[:kinds.index("compra")] and set(kinds[kinds.index("compra"):]) == {"compra"}
    assert not [o for o in fuerza.decide(st, rank, False, prices, P) if o["kind"] == "compra"]   # filtro cerrado
    st["cash"] = 7000.0                                    # sin liquidez no se compra de más
    st["positions"] = {"S005": _pos(930, 100.0)}
    buys = [o for o in fuerza.decide(st, rank, True, prices, P) if o["kind"] == "compra"]
    assert sum(o["value"] for o in buys) <= 7000 + 930 * 100 * (1 - 0.075 / 0.93) and len(buys) <= 19


def test_r_m6_ejecucion_en_la_apertura_siguiente():
    st = fuerza.new_state("2026-01-02", P)
    st["cash"] = 1000.0
    st["positions"] = {"VIEJA": _pos(50, 100.0), "GORDA": _pos(100, 100.0)}
    st["pending"] = [
        {"symbol": "NUEVA", "side": "buy", "value": 5000.0, "kind": "compra", "reason": "", "after": "2026-01-03"},
        {"symbol": "VIEJA", "side": "sell", "qty": 50, "kind": "venta", "reason": "sale", "after": "2026-01-03"},
        {"symbol": "GORDA", "side": "sell", "qty": 40, "kind": "recorte", "reason": "", "after": "2026-01-03"},
        {"symbol": "TARDE", "side": "buy", "value": 5000.0, "kind": "compra", "reason": "", "after": "2026-01-03"}]
    opens = {"NUEVA": ("2026-01-05", 20.0), "VIEJA": ("2026-01-05", 110.0), "GORDA": ("2026-01-05", 100.0),
             "TARDE": ("2026-01-03", 9.0)}                 # sin sesión posterior todavía: sigue pendiente
    done = fuerza.fill(st, opens, P)
    assert [f["symbol"] for f in done] == ["VIEJA", "GORDA", "NUEVA"]          # primero las ventas
    assert "VIEJA" not in st["positions"] and st["positions"]["GORDA"]["qty"] == 60
    assert abs(st["positions"]["NUEVA"]["qty"] - 250) < 1e-9 and st["positions"]["NUEVA"]["entry_date"] == "2026-01-05"
    cash = 1000 + (50 * 110 + 40 * 100) * (1 - P["cost"]) - 5000 * (1 + P["cost"])
    assert abs(st["cash"] - cash) < 1e-6
    assert st["trades"][0]["symbol"] == "VIEJA" and st["trades"][0]["result_pct"] == 10.0
    assert [o["symbol"] for o in st["pending"]] == ["TARDE"]
    assert fuerza.fill(st, opens, P) == []                 # repetir no ejecuta nada dos veces


def test_r_m6_splits_dividendos_y_valoracion():
    st = fuerza.new_state("2026-01-02", P)
    st["cash"] = 0.0
    st["positions"] = {"AAA": _pos(10, 200.0), "BBB": _pos(5, 50.0)}
    changed = fuerza.adjust_splits(st, lambda s, d: {"AAA": 100.0, "BBB": 50.2}[s])      # AAA hizo un split 2:1
    assert changed == ["AAA"] and st["positions"]["AAA"]["qty"] == 20 and st["positions"]["AAA"]["entry_px"] == 100.0
    divs = {"AAA": [("2026-01-01", 9.0), ("2026-02-10", 0.5)], "BBB": []}
    assert fuerza.credit_dividends(st, divs) == 10.0 and st["cash"] == 10.0
    assert fuerza.credit_dividends(st, divs) == 0.0        # el mismo dividendo no se abona dos veces
    eq = fuerza.mark(st, {"AAA": ("2026-02-13", 110.0), "BBB": ("2026-02-13", 40.0)}, "2026-02-13")
    assert eq == 10 + 20 * 110 + 5 * 40
    fuerza.mark(st, {"AAA": ("2026-02-13", 111.0)}, "2026-02-13")
    assert len(st["equity"]) == 1 and st["equity"][0]["eq"] == 10 + 20 * 111 + 5 * 40


def test_r_m8_resumen_de_la_semana():
    st = fuerza.new_state("2026-01-02", P)
    off = {"risk_on": False, "dist_pct": -0.58}
    t = fuerza.week_text(off, [], st, 100000.0, 501, P)
    assert t[0].startswith("El S&P 500 está un 0,6 % por debajo de su media de 40 semanas") and "no compra" in t[0]
    assert t[1] == "No hay órdenes esta semana." and "0 posiciones y el 0 %" in t[2] and "501 valores" in t[2]
    orders = [{"symbol": "AAA", "kind": "compra"}, {"symbol": "BBB", "kind": "compra"}, {"symbol": "CCC", "kind": "venta"}]
    t = fuerza.week_text({"risk_on": True, "dist_pct": 3.2}, orders, st, 100000.0, 501, P)
    assert "puede comprar" in t[0] and t[1] == "Hay 3 órdenes para la próxima apertura: compra de AAA y BBB; venta de CCC."


def test_r_m8_fuente_rss():
    import xml.etree.ElementTree as ET
    weeks = [{"date": "2026-12-11", "text": ["Filtro abierto.", "Hay 1 orden para la próxima apertura: compra de AAA.", "Una posición."],
              "orders": [{"symbol": "AAA", "kind": "Compra en la apertura por 5.000 $", "reason": "x"}]},
             {"date": "2026-12-04", "text": ["Filtro cerrado.", "No hay órdenes esta semana.", "Sin posiciones."], "orders": []}]
    rss = ET.fromstring(fuerza.feed(weeks, "https://ejemplo.test/sitio"))
    items = rss.findall("channel/item")
    assert len(items) == 2 and items[0].find("link").text == "https://ejemplo.test/sitio/historial.html#2026-12-11"
    assert "AAA: Compra en la apertura" in items[0].find("description").text
    assert items[1].find("title").text == "Semana del 2026-12-04: No hay órdenes esta semana."
