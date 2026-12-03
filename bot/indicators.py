"""Indicadores semanales (R-F1)."""
import pandas as pd


def add_indicators(w: pd.DataFrame, bench_close: pd.Series, cfg: dict) -> pd.DataFrame:
    """w: velas semanales con columnas open, high, low, close, volume."""
    c = cfg["stages"]
    w = w.copy()
    w["sma"] = w["close"].rolling(c["ma_weeks"]).mean()
    w["slope"] = w["sma"] / w["sma"].shift(c["slope_weeks"]) - 1
    rp = w["close"] / bench_close.reindex(w.index).ffill()
    # con menos de 52 semanas de histórico se usa la media de las disponibles (mínimo, las de la MM30)
    w["mrs"] = (rp / rp.rolling(c["rs_weeks"], min_periods=c["ma_weeks"]).mean() - 1) * 100
    prev_avg = w["volume"].shift(1).rolling(c["vol_weeks"]).mean()
    w["vol_ratio"] = w["volume"] / prev_avg
    # RSI semanal de 14 semanas (Wilder); solo lo usan las reglas de debilidad en pruebas
    delta = w["close"].diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    w["rsi"] = 100 - 100 / (1 + up / down)
    # ATR semanal de 14 semanas (Wilder)
    prev = w["close"].shift(1)
    tr = pd.concat([w["high"] - w["low"], (w["high"] - prev).abs(), (w["low"] - prev).abs()], axis=1).max(axis=1)
    w["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    return w
