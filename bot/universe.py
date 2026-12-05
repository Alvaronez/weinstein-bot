"""Universo de valores (R-U1, R-U3). Tickers en formato Yahoo."""
import functools
import io
from pathlib import Path

import pandas as pd
import requests

from .config import ROOT

UA = {"User-Agent": "Mozilla/5.0 (weinstein-bot; uso personal)"}
WIKI = {
    "sp500": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
    "nasdaq100": "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies",
    "sp400": "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies",   # solo para validar pruebas
}
# listas propias (R-U5): valores cotizados en EE. UU. que no están en los índices; un ticker por línea
LISTS = ("materias_primas", "adr_china", "adr_europa", "bitcoin")
# listas solo para pruebas: el S&P 500 tal como estaba en diciembre de 2016 y todos sus miembros desde 2000
# (fuente: github.com/fja05680/sp500, licencia MIT)
TEST_LISTS = ("sp500_2016", "sp500_hist", "sp400_hist", "sp600_hist")
SP500_ALT = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"


def _from_wikipedia(url: str) -> list[str]:
    html = requests.get(url, headers=UA, timeout=30).text
    for t in pd.read_html(io.StringIO(html)):
        if not 90 <= len(t) <= 600:
            continue
        for col in t.columns:
            name = " ".join(map(str, col)) if isinstance(col, tuple) else str(col)
            if "symbol" in name.lower() or "ticker" in name.lower():
                return [str(s).strip().replace(".", "-") for s in t[col]]
    seen = [(len(t), [str(c) for c in t.columns][:6]) for t in pd.read_html(io.StringIO(html))]
    raise ValueError(f"tabla de componentes no encontrada; tablas: {seen[:12]}")


def _index(name: str) -> list[str]:
    """Descarga los componentes; si falla, usa la última lista guardada."""
    cache: Path = ROOT / "universe" / f"{name}.txt"
    if name in LISTS + TEST_LISTS:
        return cache.read_text(encoding="utf-8").split()
    try:
        try:
            tickers = _from_wikipedia(WIKI[name])
        except Exception:
            if name != "sp500":
                raise
            df = pd.read_csv(io.StringIO(requests.get(SP500_ALT, headers=UA, timeout=30).text))
            tickers = [s.replace(".", "-") for s in df["Symbol"]]
        cache.write_text("\n".join(tickers) + "\n", encoding="utf-8")
        return tickers
    except Exception as exc:
        if cache.exists():
            print(f"  aviso: no se pudo actualizar {name} ({exc}); se usa la lista guardada")
            return cache.read_text(encoding="utf-8").split()
        print(f"  aviso: {name} no disponible ({exc})")
        return []


@functools.lru_cache(maxsize=1)
def _groups() -> dict[str, str]:
    out: dict[str, str] = {}
    for name in LISTS:
        path = ROOT / "universe" / f"{name}.txt"
        if path.exists():
            for t in path.read_text(encoding="utf-8").split():
                out.setdefault(t, name)
    return out


def group_of(ticker: str) -> str | None:
    """Lista propia a la que pertenece un valor (materias_primas, adr_china, adr_europa), o None."""
    return _groups().get(ticker)


def build(cfg: dict) -> dict[str, str]:
    """Devuelve {ticker: 'US'|'EU'}."""
    u = cfg["universe"]
    markets: dict[str, str] = {}
    if u.get("stoxx600"):
        for t in pd.read_csv(ROOT / "universe" / "stoxx600.csv")["ticker"]:
            markets[t] = "EU"
    for name in ("sp500", "nasdaq100") + LISTS:
        if u.get(name):
            for t in _index(name):
                markets[t] = "US"
    for t in u.get("extra") or []:
        markets[t] = "US"
    return markets
