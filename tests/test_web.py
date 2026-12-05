import json
import xml.etree.ElementTree as ET

from bot import web
from tests.helpers import BREAKOUT, STAGE2_SETUP, analyzed, spike

ANALYSIS = {"date": "2026-12-05", "market": {"stage": 3}, "universe_size": 703,
            "reason_counts": {"ruptura sin volumen": 120, "sin margen": 30},
            "week_orders": [
                {"symbol": "AAA", "kind": "Compra a 105,04 $ · stop en 91,20 $", "reason": "Fase 2; rompió 101"},
                {"symbol": "BBB", "kind": "Compra en retroceso a 50,00 $ · stop en 44,00 $", "reason": "..."},
                {"symbol": "CCC", "kind": "Venta parcial (50 % de la posición)", "reason": "Fase 3"},
                {"symbol": "DDD", "kind": "Venta por rotación, solo si se ejecuta la compra de AAA", "reason": "..."},
                {"symbol": "EEE", "kind": "Subir el stop de pérdidas a 120,00 $", "reason": "..."}]}


def test_r_w6_resumen_semanal_en_tres_frases():
    s = web.weekly_summary(ANALYSIS, 7, 41.6)
    assert s["text"][0] == "El S&P 500 está en Fase 3 (techo): las compras nuevas arriesgan la mitad."
    assert s["text"][1] == ("Hay 4 órdenes nuevas: compra de AAA y BBB; venta parcial de CCC; stop más alto en EEE.")
    assert s["text"][2].startswith("La cartera tiene 7 posiciones y el 42 % del capital invertido. Se analizaron 703")
    assert "ruptura sin volumen" in s["text"][2] and len(s["orders"]) == 5
    vacio = web.weekly_summary({**ANALYSIS, "week_orders": [], "reason_counts": {}}, 0, 0)
    assert vacio["text"][1].startswith("No hay órdenes nuevas") and vacio["text"][2].endswith("703 valores.")


def test_r_w6_archivo_de_semanas_y_fuente_rss(tmp_path):
    p = tmp_path / "semanas.json"
    web.add_week(p, {**web.weekly_summary(ANALYSIS, 7, 41.6), "date": "2026-11-28"})
    web.add_week(p, web.weekly_summary(ANALYSIS, 7, 41.6))
    weeks = web.add_week(p, web.weekly_summary(ANALYSIS, 8, 50))        # repetir la semana la sustituye
    assert [w["date"] for w in weeks] == ["2026-12-05", "2026-11-28"] and "8 posiciones" in weeks[0]["text"][2]
    assert json.loads(p.read_text(encoding="utf-8")) == weeks
    rss = ET.fromstring(web.feed(weeks, "https://ejemplo.test/bot"))
    items = rss.findall("channel/item")
    assert len(items) == 2 and items[0].find("link").text == "https://ejemplo.test/bot/historial.html#2026-12-05"
    assert "AAA: Compra a 105,04 $" in items[0].find("description").text


def test_r_w7_fases_de_cada_valor():
    data = {"SPY": analyzed(STAGE2_SETUP), "AAA": analyzed(BREAKOUT, spike(BREAKOUT)), "SAP": analyzed(STAGE2_SETUP)}
    out = web.stages(data, {"AAA": "US", "SAP": "US", "ZZZ": "US", "ASML.AS": "EU"}, "2026-12-05")
    assert [i["s"] for i in out["items"]] == ["AAA", "SAP"] and sum(out["counts"].values()) == 2
    assert out["items"][1]["g"] == "adr_europa" and out["items"][0]["f"] in (1, 2, 3, 4)
    c = web.candles(data["AAA"], 10)
    assert len(c["candles"]) == 10 == len(c["sma"]) and len(c["candles"][0]) == 5


def test_r_w8_operaciones_cerradas_a_partir_de_las_ejecuciones():
    def o(sym, side, qty, px, when, typ="limit", cid="wb-entc-x"):
        return {"symbol": sym, "side": side, "filled_qty": qty, "filled_avg_price": px, "filled_at": when,
                "type": typ, "client_order_id": cid}
    orders = [o("AAA", "buy", 10, 100.0, "2026-01-05T15:00:00Z"), o("AAA", "buy", 5, 110.0, "2026-02-02T15:00:00Z"),
              o("AAA", "sell", 5, 120.0, "2026-03-02T14:30:00Z", "market", "wb-red-x"),
              o("AAA", "sell", 10, 130.0, "2026-04-06T14:30:00Z", "stop", ""),
              o("BBB", "buy", 3, 50.0, "2026-04-07T15:00:00Z"),                      # sigue abierta: no cuenta
              o("CCC", "buy", 4, 20.0, "2026-05-04T15:00:00Z"),
              o("CCC", "sell", 4, 18.0, "2026-06-01T14:30:00Z", "market", "wb-rot-x"),
              {"symbol": "DDD", "side": "buy", "filled_qty": 0, "filled_avg_price": None, "filled_at": None}]
    trips, events = web.round_trips(orders)
    assert [t["symbol"] for t in trips] == ["CCC", "AAA"]                           # la más reciente primero
    a = trips[1]
    assert (a["entry_date"], a["exit_date"], a["buys"], a["exit"]) == ("2026-01-05", "2026-04-06", 2, "Stop")
    assert a["avg_buy"] == 103.33 and a["avg_sell"] == 126.67 and a["result_pct"] == 22.58 and a["pnl"] == 350.0
    assert trips[0]["exit"] == "Rotación" and trips[0]["result_pct"] == -10.0
    assert len(events["AAA"]) == 4 and events["AAA"][2]["why"] == "Venta por debilidad" and "DDD" not in events
