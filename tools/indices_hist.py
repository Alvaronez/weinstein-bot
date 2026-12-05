"""Composición histórica del S&P 400 (medianas) y del S&P 600 (pequeñas), reconstruida con las versiones
antiguas de las listas de Wikipedia: para cada fin de trimestre se lee la lista tal como estaba ese día.

    python -m tools.indices_hist [primer_año]

Escribe universe/sp400_hist.txt, universe/sp600_hist.txt (todos los que han pasado por la lista) y
universe/sp1000_intervals.csv (ticker, index, start_date, end_date). Solo para pruebas de validación:
permite simular comprando únicamente valores que en esa fecha estaban en el índice.
"""
import csv
import datetime as dt
import io
import re
import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
PAGES = {"sp400": ("List_of_S&P_400_companies", 300, 460), "sp600": ("List_of_S&P_600_companies", 450, 700)}
API = "https://en.wikipedia.org/w/api.php"
UA = {"User-Agent": "weinstein-bot/1.0 (pruebas de validación; https://github.com/Alvaronez/weinstein-bot)"}


def quarter_ends(first_year: int) -> list[dt.date]:
    out, today = [], dt.date.today()
    for y in range(first_year, today.year + 1):
        for m in (3, 6, 9, 12):
            d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
            if d < today:
                out.append(d)
    return out


def revision(title: str, day: dt.date) -> int | None:
    """Identificador de la última versión de la página anterior al final de ese día."""
    r = requests.get(API, headers=UA, timeout=40, params={
        "action": "query", "prop": "revisions", "titles": title, "rvlimit": 1, "rvdir": "older",
        "rvstart": f"{day.isoformat()}T23:59:59Z", "rvprop": "ids|timestamp", "format": "json", "redirects": 1})
    for page in r.json().get("query", {}).get("pages", {}).values():
        for rev in page.get("revisions", []):
            return rev["revid"]
    return None


def tickers(revid: int, lo: int, hi: int) -> set[str]:
    html = requests.get("https://en.wikipedia.org/w/index.php", headers=UA, timeout=60, params={"oldid": revid}).text
    best: set[str] = set()
    for t in pd.read_html(io.StringIO(html)):
        if not lo <= len(t) <= hi:
            continue
        for col in t.columns:
            name = " ".join(map(str, col)) if isinstance(col, tuple) else str(col)
            if "symbol" in name.lower() or "ticker" in name.lower():
                syms = set()
                for raw in t[col].dropna().map(str):
                    s = raw.split(":")[-1].strip().upper().replace(".", "-")
                    s = re.sub(r"\[.*?\]", "", s).strip()
                    if re.fullmatch(r"[A-Z]{1,5}(-[A-Z]{1,2})?", s):
                        syms.add(s)
                if len(syms) > len(best):
                    best = syms
    return best if len(best) >= lo * 0.9 else set()


def main():
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 2008
    rows = []
    for index, (title, lo, hi) in PAGES.items():
        snaps, last_rev = [], None
        for d in quarter_ends(first):
            try:
                rev = revision(title, d)
                syms = (snaps[-1][1] if rev == last_rev and snaps else tickers(rev, lo, hi)) if rev else set()
            except Exception as exc:
                print(f"{index} {d}: error {exc}", flush=True)
                continue
            if syms:
                snaps.append((d.isoformat(), syms))
                last_rev = rev
            print(f"{index} {d}: versión {rev}, {len(syms)} valores", flush=True)
            time.sleep(0.4)
        if not snaps:
            print(f"{index}: sin datos")
            continue
        ever = sorted(set().union(*(s for _, s in snaps)))
        (ROOT / "universe" / f"{index}_hist.txt").write_text("\n".join(ever) + "\n", encoding="utf-8")
        for sym in ever:
            start = None
            for i, (d, s) in enumerate(snaps):
                if sym in s and start is None:
                    start = d
                if start is not None and (sym not in s or i == len(snaps) - 1):
                    rows.append((sym, index, start, "" if sym in s else d))
                    start = None
        turn = [len(snaps[i][1] - snaps[i - 1][1]) for i in range(1, len(snaps))]
        print(f"{index}: {len(snaps)} fechas ({snaps[0][0]} a {snaps[-1][0]}), {len(ever)} valores distintos; "
              f"altas por trimestre: mediana {sorted(turn)[len(turn) // 2] if turn else 0}, máximo {max(turn) if turn else 0}")
    with open(ROOT / "universe" / "sp1000_intervals.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "index", "start_date", "end_date"])
        w.writerows(rows)


if __name__ == "__main__":
    main()
