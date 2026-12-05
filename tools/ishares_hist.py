"""Composición histórica del S&P 400 (medianas) y del S&P 600 (pequeñas) a partir de las carteras
que publica iShares de sus fondos IJH e IJR en cada fecha.

    python -m tools.ishares_hist [primer_año]

Escribe universe/sp400_hist.txt, universe/sp600_hist.txt (todos los que han pasado por el índice) y
universe/sp1000_intervals.csv (ticker, index, start_date, end_date). Solo para pruebas de validación:
permite simular comprando únicamente valores que en esa fecha estaban en el índice.
"""
import csv
import datetime as dt
import io
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
FUNDS = {"sp400": ("IJH", 239763), "sp600": ("IJR", 239774)}
URL = ("https://www.ishares.com/us/products/{pid}/x/1467271812596.ajax"
       "?fileType=csv&fileName={t}_holdings&dataType=fund&asOfDate={d}")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"}


def quarter_ends(first_year: int) -> list[dt.date]:
    out, today = [], dt.date.today()
    for y in range(first_year, today.year + 1):
        for m in (3, 6, 9, 12):
            d = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
            while d.weekday() > 4:
                d -= dt.timedelta(days=1)
            if d < today:
                out.append(d)
    return out


def holdings(ticker: str, pid: int, day: dt.date) -> tuple[set[str], str]:
    """Tickers de renta variable de la cartera del fondo en esa fecha (o los días hábiles anteriores)."""
    for back in range(5):
        d = day - dt.timedelta(days=back)
        if d.weekday() > 4:
            continue
        try:
            text = requests.get(URL.format(pid=pid, t=ticker, d=d.strftime("%Y%m%d")), headers=UA, timeout=40).text
        except Exception as exc:
            print(f"  {ticker} {d}: {exc}")
            continue
        lines = text.lstrip("﻿").splitlines()
        head = next((i for i, ln in enumerate(lines) if ln.startswith("Ticker,")), None)
        if head is None:
            continue
        syms = set()
        for row in csv.DictReader(io.StringIO("\n".join(lines[head:]))):
            if (row.get("Asset Class") or "").strip() != "Equity":
                continue
            s = (row.get("Ticker") or "").strip().upper().replace(".", "-").replace(" ", "-")
            if s and s != "-" and s.replace("-", "").isalnum():
                syms.add(s)
        if len(syms) >= 200:
            return syms, lines[0][:70]
        time.sleep(0.4)
    return set(), ""


def probe():
    """Enseña qué direcciones de descarga menciona la página del fondo y prueba unas cuantas con fecha."""
    import html as H
    import re
    page = H.unescape(requests.get("https://www.ishares.com/us/products/239774/ishares-core-sp-smallcap-etf", headers=UA, timeout=60).text)
    for pat in (r'[\w/\-.:]*latest-holdings[\w/\-.?=&%]*', r'[\w/\-.:]{0,80}\.(?:csv|ajax|json)[\w\-.?=&%]{0,120}',
                r'"[\w]*(?:[Dd]ownload|[Ee]xport|[Hh]oldingsUrl|ajaxU[rR][iIlL])[\w]*":"[^"]{0,160}"', r'"asOfDate[^,}]{0,60}'):
        found = sorted(set(re.findall(pat, page)))
        print(pat[:40], "->", len(found))
        for f in found[:25]:
            print("    ", f[:230])
    i = page.find("latest-holdings")
    print("contexto:", repr(page[max(0, i - 500):i + 300]) if i >= 0 else "no aparece latest-holdings")
    base = "https://www.ishares.com/us/products/239774/x/"
    for tail in ("latest-holdings.csv?asOfDate=2019-12-31", "latest-holdings.csv?date=20191231", "holdings.csv?asOfDate=20191231",
                 "historical-holdings.csv?asOfDate=20191231", "latest-holdings.csv?siteEntryPassthrough=true&asOfDate=20191231",
                 "1467271812596.ajax?tab=all&fileType=json&asOfDate=20191231", "holdings?asOfDate=20191231&fileType=csv"):
        try:
            r = requests.get(base + tail, headers=UA, timeout=60)
            print(r.status_code, len(r.text), repr(r.text[:90]), "|", tail, flush=True)
        except Exception as exc:
            print("ERROR", exc, tail)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "probe":
        return probe()
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 2006
    days = quarter_ends(first)
    rows = []
    for index, (ticker, pid) in FUNDS.items():
        snaps = []
        for d in days:
            syms, title = holdings(ticker, pid, d)
            if syms:
                snaps.append((d.isoformat(), syms))
            print(f"{index} {d}: {len(syms)} valores  {title}", flush=True)
            time.sleep(0.5)
        if not snaps:
            print(f"{index}: sin datos")
            continue
        ever = sorted(set().union(*(s for _, s in snaps)))
        (ROOT / "universe" / f"{index}_hist.txt").write_text("\n".join(ever) + "\n", encoding="utf-8")
        dates = [d for d, _ in snaps]
        for sym in ever:
            start = None
            for i, (d, s) in enumerate(snaps):
                if sym in s and start is None:
                    start = d
                if start is not None and (sym not in s or i == len(snaps) - 1):
                    end = "" if sym in s else d          # sigue dentro en la última foto, o salió antes de esta
                    rows.append((sym, index, start, end))
                    start = None
        print(f"{index}: {len(snaps)} fechas ({dates[0]} a {dates[-1]}), {len(ever)} valores distintos")
    with open(ROOT / "universe" / "sp1000_intervals.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "index", "start_date", "end_date"])
        w.writerows(rows)


if __name__ == "__main__":
    main()
