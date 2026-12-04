"""Convierte las decisiones de la estrategia en órdenes (ciclo semanal y guardián diario)."""
import datetime as dt
import json
import math
import uuid
from pathlib import Path

from . import strategy
from .broker import BrokerError, currency, to_alpaca, to_yahoo

PREFIX = "wb"


# ------------------------------------------------------------------ estado

def load_state(state_dir: Path) -> dict:
    def read(name):
        p = state_dir / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {"positions": read("positions.json"), "pending": read("pending.json")}


def save_state(state_dir: Path, state: dict) -> None:
    state_dir.mkdir(exist_ok=True)
    for name in ("positions", "pending"):
        (state_dir / f"{name}.json").write_text(
            json.dumps(state[name], indent=2, ensure_ascii=False), encoding="utf-8")


def sync_fills(positions: list[dict], state: dict, today: str) -> None:
    """Alinea el estado con el bróker: altas, segundas compras y posiciones cerradas."""
    held = {p["symbol"]: p for p in positions}
    for sym, p in held.items():
        st = state["positions"].get(sym)
        if st is None:
            pend = state["pending"].pop(sym, None)
            both = bool(pend) and len(pend["qtys"]) == 2 and p["qty"] > pend["qtys"][0]
            state["positions"][sym] = st = {
                "stop": pend["stop"] if pend else None,
                "entry_date": today,
                "flags": [],
                "tranches": 2 if both else 1,
                "zone": pend.get("zone") if pend else None,
                "reason": pend["reason"] if pend else "posición ya existente en la cuenta",
                "qty0": p["qty"], "adds": 0,
                # referencia de las ampliaciones por avance (R-E5f)
                "e0": p["avg_entry_price"], "atr0": pend.get("atr") if pend else None,
                "full": (pend.get("full") if pend else None) or p["qty"], "steps": 0,
            }
        elif p["qty"] > st.get("qty", p["qty"]):     # se ejecutó la compra en retroceso o una ampliación
            st["tranches"] = 2
            add = st.pop("pending_add", None)
            if add and add.get("step"):
                st["steps"] = st.get("steps", 0) + 1
            elif add:
                st["adds"] = st.get("adds", 0) + 1
                st["zone"] = add["zone"]
            state["pending"].pop(sym, None)
        st["qty"] = p["qty"]
    for sym in set(state["positions"]) - set(held):
        del state["positions"][sym]


# ----------------------------------------------------------------- órdenes

def _cid(kind: str, sym: str) -> str:
    return f"{PREFIX}-{kind}-{sym}-{uuid.uuid4().hex[:8]}"


def _cancel_sells(broker, sym: str, orders: list[dict]) -> None:
    ids = [o["id"] for o in orders if o["symbol"] == sym and o["side"] == "sell"]
    for i in ids:
        broker.cancel(i)
    broker.wait_cancelled(ids)


def idle_symbol(cfg: dict) -> str | None:
    """Valor en el que se aparca la liquidez libre (v2), o None si está desactivado."""
    i = cfg.get("idle") or {}
    return i.get("symbol") if i.get("symbol") and float(i.get("fraction") or 0) > 0 else None


def _buy_market(broker, sym: str, qty: float, kind: str) -> None:
    broker.submit({"symbol": sym, "qty": str(qty), "side": "buy", "type": "market",
                   "time_in_force": "day", "client_order_id": _cid(kind, sym)})


def _rebalance_idle(broker, cfg: dict, acct: dict, idle_pos: dict | None, needed: float, price: float | None,
                    index_ok: bool, week_orders: list, decisions: list) -> None:
    """Ajusta lo aparcado en el índice: vende para pagar las compras previstas y aparca lo que sobra."""
    sym = idle_symbol(cfg)
    if not sym or not price:
        return
    money = strategy.money
    qty = idle_pos["qty"] if idle_pos else 0.0
    held_val = qty * price
    spare = acct["cash"] - needed                      # liquidez tras pagar las compras previstas
    hold = cfg["idle"].get("rule", "siempre") == "siempre" or index_ok
    target = max(0.0, held_val + spare) * float(cfg["idle"]["fraction"]) * 0.98 if hold else 0.0
    diff = target - held_val
    band = 0.02 * acct["equity"]                       # no se opera por diferencias pequeñas
    if qty > 0 and (diff < -band or spare < 0 or not hold):
        n = min(qty, math.ceil(max(-diff, -spare, 0.0) / price)) if hold else qty
        if n > 0:
            _sell_market(broker, sym, n, "idle")
            why = ("para pagar las compras de la semana" if hold
                   else "el índice ha perdido su media de 30 semanas")
            week_orders.append({"symbol": sym, "kind": f"Vender {n:g} títulos del índice", "reason": why})
            decisions.append({"symbol": sym, "action": "Liquidez", "detail": f"venta de {n:g} títulos: {why}"})
    elif diff > band:
        n = math.floor(diff / price)
        if n > 0:
            _buy_market(broker, sym, n, "idle")
            week_orders.append({"symbol": sym, "kind": f"Aparcar liquidez: comprar {n:g} títulos del índice",
                                "reason": f"{money(n * price)} de liquidez sin usar pasan al S&P 500"})
            decisions.append({"symbol": sym, "action": "Liquidez", "detail": f"compra de {n:g} títulos del índice"})


def _sell_market(broker, sym: str, qty: float, kind: str) -> None:
    broker.submit({"symbol": sym, "qty": str(qty), "side": "sell", "type": "market",
                   "time_in_force": "day", "client_order_id": _cid(kind, sym)})


def _place_stop(broker, sym: str, qty: float, stop: float) -> None:
    broker.submit({"symbol": sym, "qty": str(qty), "side": "sell", "type": "stop",
                   "stop_price": str(stop), "time_in_force": "gtc",
                   "client_order_id": _cid("stp", sym)})


def ensure_stop(broker, pos: dict, stop: float, orders: list[dict]) -> tuple[float, str]:
    """R-S2: deja exactamente un sell stop por toda la posición. Devuelve (stop, qué se hizo)."""
    sym, qty = pos["symbol"], pos["qty"]
    stops = [o for o in orders if o["symbol"] == sym and o["side"] == "sell" and o["type"] == "stop"]
    if stops:
        stop = max(stop, max(o["stop_price"] for o in stops))   # R-S4
    if len(stops) == 1 and stops[0]["qty"] == qty and abs(stops[0]["stop_price"] - stop) < 0.005:
        return stop, "stop vigente"
    _cancel_sells(broker, sym, orders)
    if stop >= pos["current_price"]:
        _sell_market(broker, sym, qty, "exit")
        return stop, "precio bajo el stop: venta a mercado"
    _place_stop(broker, sym, qty, stop)
    return stop, "stop colocado"


def _submit_entry(broker, sym: str, qty: int, limit: float, stop: float, kind: str) -> str:
    tag = "entc" if kind == "confirmación" else "entp"
    order = {"symbol": sym, "qty": str(qty), "side": "buy", "type": "limit",
             "limit_price": str(limit), "time_in_force": "gtc", "client_order_id": _cid(tag, sym)}
    try:
        broker.submit({**order, "order_class": "oto", "stop_loss": {"stop_price": str(stop)}})
        return "con stop asociado"
    except BrokerError:
        # si Alpaca no admite la orden con stop asociado, el guardián lo pone al ejecutarse (R-S5)
        broker.submit({**order, "client_order_id": _cid(tag, sym)})
        return "stop a cargo del guardián"


# ----------------------------------------------------------- ciclo semanal

def weekly_cycle(broker, analyzed: dict, markets: dict, cfg: dict, state: dict, today: str) -> dict:
    """analyzed: {ticker Yahoo: velas analizadas}; markets: {ticker: 'US'|'EU'}."""
    acct = broker.account()
    idle_sym = idle_symbol(cfg)
    everything = broker.positions()
    idle_pos = next((p for p in everything if p["symbol"] == idle_sym), None)
    positions = [p for p in everything if p["symbol"] != idle_sym]   # el índice aparcado no se gestiona como posición
    orders = broker.open_orders()
    sync_fills(positions, state, today)
    decisions, rejected, europe = [], [], []
    week_orders = []   # lo nuevo de esta semana, para la web (R-W4)
    money = strategy.money
    reason_counts: dict[str, int] = {}

    # R-E7 · se cancelan las entradas no ejecutadas
    for o in orders:
        if o["side"] == "buy" and o["client_order_id"].startswith(f"{PREFIX}-ent"):
            broker.cancel(o["id"])
    state["pending"] = {}
    for st in state["positions"].values():
        st.pop("pending_add", None)   # ampliaciones que no llegaron a ejecutarse
    orders = [o for o in broker.open_orders() if o["side"] == "sell" and o["status"] != "held"]

    # Posiciones abiertas
    exiting = set()
    for p in positions:
        sym, st = p["symbol"], state["positions"][p["symbol"]]
        try:
            w = analyzed.get(to_yahoo(sym))
            if w is None:
                stop = st["stop"] or strategy.round_price(
                    p["avg_entry_price"] * (1 - cfg["stops"]["fallback_pct"]))
                st["stop"], note = ensure_stop(broker, p, stop, orders)
                decisions.append({"symbol": sym, "action": "Mantener",
                                  "detail": f"sin datos esta semana; {note}"})
                continue
            d = strategy.manage(w, {**st, "entry_price": p["avg_entry_price"]}, cfg)
            before = st["stop"]
            st["flags"], st["stop"] = d["flags"], d["stop"]
            st.pop("stop_moved", None)
            st.pop("last_sale", None)
            if before is not None and d["stop"] != before:
                st["stop_moved"] = [before, d["stop"]]
            st["stage"] = int(w["stage"].iloc[-1])
            st["analysis"] = strategy.describe(w, d, before, cfg, today)
            why = "; ".join(d["reasons"])
            if d["action"] == "exit":
                _cancel_sells(broker, sym, orders)
                _sell_market(broker, sym, p["qty"], "exit")
                exiting.add(sym)
                st["last_sale"] = {"pct": 100, "reason": why}
                week_orders.append({"symbol": sym, "kind": "Salida total", "reason": why})
                decisions.append({"symbol": sym, "action": "Salida total", "detail": why})
                continue
            n = 0
            if d["action"] == "reduce":
                n = max(1, math.floor(p["qty"] * d["fraction"]))
            if 0 < n < p["qty"]:
                _cancel_sells(broker, sym, orders)
                _sell_market(broker, sym, n, "red")
                rest = p["qty"] - n
                if d["stop"] < p["current_price"]:
                    _place_stop(broker, sym, rest, d["stop"])
                else:
                    _sell_market(broker, sym, rest, "exit")
                    exiting.add(sym)
                st["last_sale"] = {"pct": round(n / p["qty"] * 100), "reason": why}
                causa = "; ".join(x for x in d["reasons"] if not x.startswith("stop subido"))
                week_orders.append({"symbol": sym, "reason": causa,
                                    "kind": f"Venta parcial ({st['last_sale']['pct']} % de la posición)"})
                decisions.append({"symbol": sym, "action": f"Reducir {d['fraction']:.0%}",
                                  "detail": f"venta de {n:g} títulos: {why}"})
            else:
                st["stop"], note = ensure_stop(broker, p, d["stop"], orders)
                decisions.append({"symbol": sym, "action": "Mantener", "detail": f"{why}; {note}"})
            if sym not in exiting and before is not None and st["stop"] != before:
                week_orders.append({"symbol": sym, "kind": f"Subir el stop de pérdidas a {money(st['stop'])}",
                                    "reason": f"Estaba en {money(before)}; se sube tras la última corrección"})
        except Exception as exc:  # R-X4
            decisions.append({"symbol": sym, "action": "Error", "detail": str(exc)[:200]})

    # Filtro de mercado (R-E3e, R-E4)
    bench = analyzed.get(cfg["benchmark"]["us"])
    market_stage = int(bench["stage"].iloc[-1]) if bench is not None else 0

    # Candidatos
    setups = []
    for ysym, w in analyzed.items():
        if ysym not in markets:
            continue
        try:
            setup, reason, near = strategy.check_entry(w, cfg)
        except Exception as exc:
            setup, reason, near = None, f"error: {exc}", False
        if setup:
            setups.append({"symbol": to_alpaca(ysym) if markets[ysym] == "US" else ysym,
                           "market": markets[ysym], "currency": currency(ysym), **setup})
        elif near:
            rejected.append({"symbol": to_alpaca(ysym), "market": markets[ysym], "reason": reason})
        else:
            key = reason.split(" (")[0]
            reason_counts[key] = reason_counts.get(key, 0) + 1
    setups.sort(key=lambda s: -s["mrs"])   # R-E6

    free = cfg["risk"]["max_positions"] - (len(positions) - len(exiting))
    # se colocan algunas órdenes más que huecos libres, porque no todas se ejecutan;
    # el guardián diario cancela las sobrantes en cuanto la cartera se llena
    slots = free + cfg["risk"].get("overbook", 0) if free > 0 else 0

    # R-E8 · rotación: posiciones que saldrían para hacer hueco a una señal fuerte si la cartera está llena.
    # Solo se vende cuando la compra nueva ya se ha ejecutado (lo hace el guardián diario).
    rot = cfg.get("rotation") or {}
    victims = []
    if rot.get("enabled"):
        for p in positions:
            st = state["positions"][p["symbol"]]
            if p["symbol"] in exiting or not st.get("entry_date"):
                continue
            weeks = (dt.date.fromisoformat(today) - dt.date.fromisoformat(st["entry_date"])).days / 7
            perf = p["current_price"] / p["avg_entry_price"] - 1
            if weeks >= rot["min_weeks"] and perf < 0:
                victims.append((perf, p["symbol"]))
        victims = sorted(victims)[:rot.get("max_per_week", 2)]
    state["rotation"] = {"out": [s for _, s in victims]} if victims else {}
    rot_slots = len(victims) if free <= 0 else 0
    rot_used = 0
    budget = acct["cash"] + (idle_pos["qty"] * idle_pos["current_price"] if idle_pos else 0.0)
    funded = []   # coste de las compras que caben en los huecos libres: se pagan vendiendo índice si hace falta
    held = {p["symbol"] for p in positions}

    # R-E5f · ampliación por avance (regla de las tortugas): media posición más cada vez que el cierre semanal
    # supera el precio de compra en una y en dos veces el rango medio semanal (ATR) que había al comprar
    if cfg["entry"].get("scale") == "tortuga" and market_stage != 4:
        for p in positions:
            sym, st = p["symbol"], state["positions"][p["symbol"]]
            w = analyzed.get(to_yahoo(sym))
            k = st.get("steps", 0)
            if (w is None or sym in exiting or st.get("flags") or st.get("last_sale") or k >= 2
                    or not st.get("e0") or not st.get("atr0") or not st.get("full") or not st.get("stop")):
                continue
            close = float(w["close"].iloc[-1])
            level = st["e0"] + (k + 1) * st["atr0"]
            if close < level:
                continue
            limit = strategy.round_price(close * (1 + cfg["entry"]["confirm_buffer"]))
            qty = min(int(st["full"] * 0.5),
                      int((cfg["risk"]["max_position_pct"] * acct["equity"] - p["qty"] * limit) // limit))
            if qty < 1 or qty * limit > budget or limit <= st["stop"]:
                continue
            try:
                _submit_entry(broker, sym, qty, limit, st["stop"], "confirmación")
            except BrokerError as exc:
                rejected.append({"symbol": sym, "market": "US",
                                 "reason": f"orden rechazada por Alpaca: {str(exc)[:120]}"})
                continue
            budget -= qty * limit
            funded.append(qty * limit)
            why = (f"Ampliación {k + 1} de 2: el cierre semanal ({close:.2f}) supera el precio de compra "
                   f"({st['e0']:.2f}) en {k + 1} {'vez' if k == 0 else 'veces'} su rango medio semanal "
                   f"({st['atr0']:.2f})")
            st["pending_add"] = {"step": True, "zone": st.get("zone"), "qty": qty, "reason": why}
            week_orders.append({"symbol": sym, "reason": why,
                                "kind": f"Ampliar la posición a {money(limit)} · stop en {money(st['stop'])}"})
            decisions.append({"symbol": sym, "action": "Ampliación",
                              "detail": f"{qty} títulos a {limit:.2f}; stop {st['stop']:.2f}. {why}"})

    for s in setups:
        sym = s["symbol"]
        if s["market"] != "US":
            europe.append(s)
            continue
        todo = s["orders"]
        single = bool(cfg["entry"].get("full_first"))
        if sym in held and single:
            # v3 · ampliación: nueva ruptura confirmada esta semana, por encima de la anterior,
            # con la posición sin señales de debilidad y el stop ya sobre el precio de compra
            st = state["positions"][sym]
            p = next(x for x in positions if x["symbol"] == sym)
            pyr = cfg["entry"].get("pyramid", 0)
            if (not pyr or sym in exiting or st.get("flags") or st.get("adds", 0) >= pyr or s["weeks_ago"] != 0
                    or st.get("pending_add")   # ya lleva una ampliación por avance esta semana
                    or not st.get("zone") or s["zone"] <= st["zone"] * 1.005 or not st.get("stop")
                    or st["stop"] < p["avg_entry_price"] or market_stage == 4):
                continue
            limit = s["orders"][0]["limit"]
            if limit <= st["stop"]:
                continue
            qty = min(strategy.position_size(acct["equity"], limit, st["stop"], cfg, market_stage),
                      int(st.get("qty0") or p["qty"]))
            qty = min(qty, int((cfg["risk"]["max_position_pct"] * acct["equity"] - p["qty"] * limit) // limit))
            if qty < 1 or qty * limit > budget:
                continue
            try:
                _submit_entry(broker, sym, qty, limit, st["stop"], "confirmación")
            except BrokerError as exc:
                rejected.append({"symbol": sym, "market": "US",
                                 "reason": f"orden rechazada por Alpaca: {str(exc)[:120]}"})
                continue
            budget -= qty * limit
            funded.append(qty * limit)
            st["pending_add"] = {"zone": s["zone"], "qty": qty,
                                 "reason": "Ampliación: nueva ruptura con la posición ya protegida. " + s["reason"]}
            week_orders.append({"symbol": sym, "reason": st["pending_add"]["reason"],
                                "kind": f"Ampliar la posición a {money(limit)} · stop en {money(st['stop'])}"})
            decisions.append({"symbol": sym, "action": "Ampliación",
                              "detail": f"{qty} títulos a {limit:.2f}; stop {st['stop']:.2f}. {s['reason']}"})
            continue
        if sym in held:
            st = state["positions"][sym]
            # R-E6: a una posición abierta solo se le añade la compra en retroceso,
            # una vez, y nunca si ya ha dado señales de debilidad
            if sym in exiting or st.get("tranches", 1) >= 2 or st.get("flags"):
                continue
            # la segunda mitad solo vale para la misma ruptura que originó la primera
            if st.get("zone") and abs(s["zone"] / st["zone"] - 1) >= 0.005:
                continue
            todo = [o for o in todo if o["kind"] == "retroceso"]
            if not todo:
                continue
        if market_stage == 4:
            rejected.append({"symbol": sym, "market": "US",
                             "reason": "S&P 500 en Fase 4: no se abren posiciones"})
            continue
        full = strategy.position_size(acct["equity"], max(o["limit"] for o in s["orders"]),
                                      s["stop"], cfg, market_stage, s.get("mrs"))
        half = full if single else full // 2
        cost = sum(half * o["limit"] for o in todo)
        if half < 1:
            rejected.append({"symbol": sym, "market": "US", "reason": "tamaño inferior a 1 título por compra"})
        elif sym not in held and slots <= 0 and not (rot_used < rot_slots and s["mrs"] >= rot["min_signal_mrs"]):
            rejected.append({"symbol": sym, "market": "US",
                             "reason": "cartera completa: candidatos con más MRS por delante"})
        elif cost > budget:
            rejected.append({"symbol": sym, "market": "US", "reason": "liquidez insuficiente"})
        else:
            placed = []
            for o in todo:
                try:
                    note = _submit_entry(broker, sym, half, o["limit"], s["stop"], o["kind"])
                    placed.append(f"{o['kind']} a {o['limit']:.2f}")
                    nombre = ("Compra en retroceso" if o["kind"] == "retroceso"
                              else "Compra tras ruptura confirmada")
                    week_orders.append({"symbol": sym, "reason": s["reason"],
                                        "kind": f"{nombre} a {money(o['limit'])} · stop en {money(s['stop'])}"})
                except BrokerError as exc:
                    rejected.append({"symbol": sym, "market": "US",
                                     "reason": f"orden rechazada por Alpaca: {str(exc)[:120]}"})
            if not placed:
                continue
            rotating = sym not in held and slots <= 0
            if rotating:   # compra por rotación: al ejecutarse, el guardián vende la posición más débil
                out_sym, out_perf = victims[rot_used][1], victims[rot_used][0]
                rot_used += 1
                why = (f"Rotación: si esta compra se ejecuta, se vende {out_sym} "
                       f"({out_perf:+.1%} desde su compra) para hacerle hueco")
                for wo in week_orders:
                    if wo["symbol"] == sym and wo.get("reason") == s["reason"]:
                        wo["reason"] = f"{why}. {s['reason']}"
                decisions.append({"symbol": out_sym, "action": "Candidata a rotación",
                                  "detail": f"saldría si se ejecuta la compra de {sym}; {out_perf:+.1%} desde su compra"})
            elif sym not in held:
                slots -= 1
            budget -= cost
            if len(funded) < free:
                funded.append(cost)
            state["pending"][sym] = {"stop": s["stop"], "qtys": [half] * len(placed), "reason": s["reason"],
                                     "zone": s["zone"], "rank": len(state["pending"]),
                                     "atr": s.get("atr"), "full": full, "mrs": s.get("mrs"),
                                     "rotation": rotating}
            decisions.append({"symbol": sym, "action": "Orden de compra",
                              "detail": f"{half} títulos por compra: {' y '.join(placed)}; "
                                        f"stop de pérdidas {s['stop']:.2f} ({note}). {s['reason']}"})

    index_ok = bench is not None and float(bench["close"].iloc[-1]) > float(bench["sma"].iloc[-1])
    idle_price = (idle_pos["current_price"] if idle_pos
                  else float(analyzed[to_yahoo(idle_sym)]["close"].iloc[-1])
                  if idle_sym and to_yahoo(idle_sym) in analyzed else None)
    try:
        _rebalance_idle(broker, cfg, acct, idle_pos, sum(funded), idle_price, index_ok, week_orders, decisions)
    except BrokerError as exc:   # R-X4
        decisions.append({"symbol": idle_sym, "action": "Error", "detail": str(exc)[:200]})

    return {
        "date": today,
        "market": {"stage": market_stage,
                   **(strategy.snapshot(bench) if bench is not None else {})},
        "universe_size": len(markets),
        "week_orders": sorted(week_orders, key=lambda r: r["symbol"]),
        "decisions": decisions,
        "rejected": rejected,
        "reason_counts": reason_counts,
        "europe_signals": europe[:40],
    }


# --------------------------------------------------------- guardián diario

def guard_cycle(broker, cfg: dict, state: dict, today: str) -> list[str]:
    """R-S5: asegura que cada posición tiene su stop. No toma otras decisiones."""
    idle_sym = idle_symbol(cfg)
    everything = broker.positions()
    idle_pos = next((p for p in everything if p["symbol"] == idle_sym), None)
    positions = [p for p in everything if p["symbol"] != idle_sym]
    sync_fills(positions, state, today)
    every = broker.open_orders()
    orders = [o for o in every if o["side"] == "sell" and o["status"] != "held"]
    log = []
    # cartera llena: se cancelan las órdenes de compra sobrantes, empezando por las de menor prioridad
    held = {p["symbol"] for p in positions}
    entries = [o for o in every if o["side"] == "buy" and o["client_order_id"].startswith(f"{PREFIX}-ent")
               and o["symbol"] not in held]
    free = max(0, cfg["risk"]["max_positions"] - len(positions))
    waiting = sorted({o["symbol"] for o in entries},
                     key=lambda s: state["pending"].get(s, {}).get("rank", 10 ** 6))
    # R-E8 · rotación: con la cartera llena siguen vivas las compras de señales fuertes, una por cada
    # posición que puede salir; y si una de ellas se ha ejecutado, se vende la posición más débil
    rot = cfg.get("rotation") or {}
    outs = [s for s in state.get("rotation", {}).get("out", []) if s in held] if rot.get("enabled") else []
    selling = {o["symbol"] for o in every if o["side"] == "sell" and o["type"] == "market"}
    over = len(positions) - cfg["risk"]["max_positions"] - len(selling & held)
    while over > 0 and outs:
        sym = outs.pop(0)
        p = next(x for x in positions if x["symbol"] == sym)
        try:
            _cancel_sells(broker, sym, orders)
            _sell_market(broker, sym, p["qty"], "rot")
            state["positions"][sym]["last_sale"] = {"pct": 100, "reason": "rotación: hace hueco a una señal más fuerte"}
            log.append(f"{sym}: venta por rotación, hace hueco a una compra ya ejecutada")
        except BrokerError as exc:
            log.append(f"{sym}: error en la venta por rotación: {exc}")
        over -= 1
    if rot.get("enabled"):
        state["rotation"] = {"out": outs} if outs else {}
        orders = [o for o in broker.open_orders() if o["side"] == "sell" and o["status"] != "held"]
    strong = [s for s in waiting[free:]
              if (state["pending"].get(s, {}).get("mrs") or 0) >= rot.get("min_signal_mrs", 10 ** 9)][:len(outs)]
    for sym in [s for s in waiting[free:] if s not in strong]:
        for o in entries:
            if o["symbol"] == sym:
                broker.cancel(o["id"])
        state["pending"].pop(sym, None)
        log.append(f"{sym}: orden de compra cancelada, cartera completa")
    # si una compra dejó la liquidez en negativo, se vende índice aparcado para cubrirla
    cash = broker.account()["cash"]
    if idle_pos and cash < 0 and not any(o["symbol"] == idle_sym and o["side"] == "sell" for o in every):
        n = min(idle_pos["qty"], math.ceil(-cash * 1.02 / idle_pos["current_price"]))
        _sell_market(broker, idle_sym, n, "idle")
        log.append(f"{idle_sym}: venta de {n:g} títulos del índice para cubrir las compras ejecutadas")
    for p in positions:
        st = state["positions"][p["symbol"]]
        if any(o["symbol"] == p["symbol"] and o["type"] == "market" for o in orders):
            log.append(f"{p['symbol']}: venta pendiente de ejecutar, no se toca")
            continue
        stop = st["stop"] or strategy.round_price(
            p["avg_entry_price"] * (1 - cfg["stops"]["fallback_pct"]))
        try:
            st["stop"], note = ensure_stop(broker, p, stop, orders)
        except BrokerError as exc:
            note = f"error: {exc}"
        log.append(f"{p['symbol']}: {note} ({st['stop']})")
    return log
