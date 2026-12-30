"""外部財務資料。python external_finance.py --source all --start 2025-01

lookup("2330", "2026-12-30") 各來源最新一期；history=True 取歷期可見版本。
總經另以 DGS10、DEXTAUS 查詢，不混入單一公司。日期一律台灣日末。
"""
import argparse
from calendar import monthrange
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
import json
from pathlib import Path
import sqlite3
import time

import requests
from bs4 import BeautifulSoup

DEFAULT_DB = Path(__file__).resolve().parent / ".financial_data" / "external.sqlite3"
TICKERS = "2330 2454 2303 3711 2379 3034 3661 3443 6239 6415".split()
PRICE = "https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json&date={}&stockNo={}"
HEADERS = {"User-Agent": "rag-practice/1.0 financial research (local educational project)"}


def _today():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def _iso(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期須為 YYYY-MM-DD")
    return value


def _record(ticker, source, url, period, available, fields, **meta):
    if not fields or _iso(period) > _iso(available):
        raise ValueError("缺少數值或可用日早於資料期間")
    return dict(ticker=ticker, source=source, source_url=url, period=period,
                available_at=available, fields=fields, **meta)


def _save(db_path, rows):
    if not rows:
        raise ValueError("無有效資料")
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS observations(
            ticker TEXT NOT NULL, source TEXT NOT NULL, period TEXT NOT NULL,
            available_at TEXT NOT NULL CHECK(available_at >= period), fact TEXT NOT NULL,
            PRIMARY KEY(ticker, source, period, available_at)) WITHOUT ROWID""")
        conn.executemany("""INSERT INTO observations VALUES(?,?,?,?,?)
            ON CONFLICT DO UPDATE SET fact=excluded.fact""",
            [(r["ticker"], r["source"], r["period"], r["available_at"],
              json.dumps(r, ensure_ascii=False, allow_nan=False)) for r in rows])


def lookup(ticker, as_of, db_path=DEFAULT_DB, *, history=False) -> list[dict]:
    """唯讀、不連網。截止日含當日；同一期只取當時已知的最新版本。"""
    _iso(as_of)
    path = Path(db_path)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='observations'").fetchone():
            return []
        rows = conn.execute("""SELECT fact FROM (
            SELECT fact, source, period, ROW_NUMBER() OVER (
                PARTITION BY source, CASE WHEN ? THEN period ELSE '' END
                ORDER BY period DESC, available_at DESC) AS rn
            FROM observations WHERE ticker=? AND available_at<=? AND period<=?)
            WHERE rn=1 ORDER BY source, period DESC""", (history, str(ticker), as_of, as_of))
        return [json.loads(r[0]) for r in rows]


def _fetch(url):
    with requests.get(url, timeout=30, headers=HEADERS) as response:
        response.raise_for_status()
        return response.content


def _number(value):
    n = Decimal(str(value).replace(",", "").strip())
    if not n.is_finite():
        raise ValueError("非有限值")
    return int(n) if n == int(n) else float(n)


def _prices(payload, ticker, month, url, observed):
    if (payload["stat"] != "OK" or payload["date"][:6] != month[:6]
            or ticker not in payload["title"].split()):
        raise ValueError("交易資料與查詢不符")
    result = []
    for values in payload["data"]:
        row = dict(zip(payload["fields"], values, strict=True))
        y, m, d = map(int, row["日期"].split("/"))
        day = date(y + 1911, m, d)
        if day.strftime("%Y%m") != month[:6] or day.isoformat() > observed:
            raise ValueError("錯誤交易日期")
        if row["收盤價"] in ("--", "---", ""):
            continue
        fields = {key: _number(row[label]) for key, label in (
            ("open_twd", "開盤價"), ("high_twd", "最高價"), ("low_twd", "最低價"),
            ("close_twd", "收盤價"), ("volume_shares", "成交股數"))}
        result.append(_record(ticker, "twse_price", url, day.isoformat(), day.isoformat(),
                              fields, basis="unadjusted_close", observed_at=observed))
    return result


def _months(start, end):
    current = date.fromisoformat(start + "-01")
    while current <= end:
        yield current
        current = (current + timedelta(days=32)).replace(day=1)


def _price_jobs(tickers, start, end):
    for month in reversed(list(_months(start, end))):
        key = month.strftime("%Y%m%d")
        for ticker in tickers:
            url = PRICE.format(key, ticker)
            yield url, lambda body, day, t=ticker, m=key, u=url: _prices(json.loads(body), t, m, u, day)


def _ingest(jobs, db_path, delay):
    total = errors = 0
    for index, (url, parse) in enumerate(jobs):
        if index:
            time.sleep(delay)
        try:
            rows = parse(_fetch(url), _today())
            _save(db_path, rows)
        except (requests.RequestException, ValueError, KeyError, TypeError, ArithmeticError) as exc:
            errors += 1
            print("ERROR", url, type(exc).__name__, flush=True)
            if isinstance(exc, requests.HTTPError) and exc.response.status_code in (403, 429):
                break
        else:
            total += len(rows)
            print(url, len(rows), flush=True)
    return {"rows": total, "errors": errors}

OPENAPI = "https://openapi.twse.com.tw/v1/opendata/"
STATEMENTS = {
    "twse_balance_sheet": ("t187ap07_L_ci", {
        "流動資產": "current_assets", "非流動資產": "noncurrent_assets", "資產總計": "assets",
        "流動負債": "current_liabilities", "非流動負債": "noncurrent_liabilities",
        "負債總計": "liabilities", "權益總計": "equity", "股本": "capital_stock",
        "保留盈餘": "retained_earnings", "每股參考淨值": "book_value_per_share_twd"}),
    "twse_income": ("t187ap06_L_ci", {
        "營業收入": "revenue", "營業成本": "cost_of_sales", "營業毛利（毛損）": "gross_profit",
        "營業費用": "operating_expenses", "營業利益（損失）": "operating_income",
        "稅前淨利（淨損）": "pretax_income", "本期淨利（淨損）": "net_income",
        "淨利（淨損）歸屬於母公司業主": "net_income_parent", "基本每股盈餘（元）": "eps_twd"}),
}
MOPS = ("https://mopsov.twse.com.tw/server-java/t164sb01?step=1&CO_ID={}"
        "&SYEAR={}&SSEASON={}&REPORT_ID=C")
# OpenAPI 無現金流量表，改讀證交所公開資訊觀測站合併財報 iXBRL。
IX_CODES = {
    "1XXX": "assets", "2XXX": "liabilities", "3XXX": "equity",
    "4000": "revenue", "5900": "gross_profit", "6900": "operating_income",
    "8200": "net_income", "8610": "net_income_parent", "9750": "eps_twd",
    "AAAA": "operating_cash_flow", "BBBB": "investing_cash_flow",
    "CCCC": "financing_cash_flow", "B02700": "ppe_purchase_cash_flow",
    "E00200": "ending_cash_and_equivalents",
}


def _quarter_end(year, quarter):
    month = quarter * 3
    return date(year, month, monthrange(year, month)[1]).isoformat()


def _metric(name):
    return name if name.endswith("_twd") else name + "_twd_thousands"


def _statements(payload, source, tickers, observed):
    endpoint, names = STATEMENTS[source]
    rows = []
    for r in payload:
        ticker = r["公司代號"].strip()
        if ticker not in tickers:
            continue
        year, q = int(r["年度"]) + 1911, int(r["季別"])
        end = _quarter_end(year, q)
        stamp = r["出表日期"]
        issued = date(int(stamp[:-4]) + 1911, int(stamp[-4:-2]), int(stamp[-2:])).isoformat()
        if not end <= issued <= observed:
            raise ValueError("出表日錯誤")
        fields = {_metric(name): _number(r[label]) for label, name in names.items()
                  if r[label] not in (None, "", "--", "-")}
        rows.append(_record(ticker, source, OPENAPI + endpoint, end, observed, fields,
                            company=r["公司名稱"], source_date=issued, quarter=f"{year}Q{q}",
                            basis="instant" if source == "twse_balance_sheet" else "ytd"))
    if sorted(row["ticker"] for row in rows) != sorted(tickers):
        raise ValueError("資料缺漏或重複")
    return rows


def _mops(body, ticker, year, q, observed):
    end = _quarter_end(year, q)
    compact = end.replace("-", "")
    soup = BeautifulSoup(body.decode("cp950", errors="replace"), "html.parser")
    if not soup.title or soup.title.text.split()[:2] != [ticker, f"{year}Q{q}"]:
        raise ValueError("非指定公司季報")
    groups = {"mops_balance_sheet": {}, "mops_income": {}, "mops_cashflow": {}}
    for row in soup.find_all("tr"):
        first = row.find("td", recursive=False)
        code = first.get_text(strip=True) if first else ""
        if code not in IX_CODES:
            continue
        instant = code in ("1XXX", "2XXX", "3XXX")
        context = ("AsOf" + compact if instant or code == "E00200"
                   else f"From{year}0101To{compact}")
        # 累計與單季欄同時存在，不能用第一個數值代替指定 context。
        tag = row.find("ix:nonfraction", contextref=context)
        if tag is None or tag.get("xsi:nil") == "true":
            continue
        eps = code == "9750"
        if (tag.get("unitref"), tag.get("scale")) != (("EarningsPerShare", "0") if eps else ("TWD", "3")):
            raise ValueError("iXBRL 單位不符")
        value = _number(tag.get_text(strip=True))
        group = "mops_balance_sheet" if instant else ("mops_income" if code.isdigit() else "mops_cashflow")
        groups[group][_metric(IX_CODES[code])] = -value if tag.get("sign") == "-" else value
    if not all(_metric(IX_CODES[k]) in groups["mops_cashflow"] for k in ("AAAA", "BBBB", "CCCC")):
        raise ValueError("缺少現金流量")
    return [_record(ticker, source, MOPS.format(ticker, year, q), end, observed, fields,
                    quarter=f"{year}Q{q}", basis="instant" if source == "mops_balance_sheet" else "ytd")
            for source, fields in groups.items()]


def _mops_jobs(tickers, start, end):
    for month in reversed(list(_months(start, end))):
        y, q = month.year, month.month // 3
        if month.month % 3 or _quarter_end(y, q) >= end.isoformat():
            continue
        for ticker in tickers:
            yield MOPS.format(ticker, y, q), lambda body, day, t=ticker, year=y, quarter=q: _mops(
                body, t, year, quarter, day)


def _openapi_jobs(tickers):
    for source, (endpoint, _) in STATEMENTS.items():
        yield OPENAPI + endpoint, lambda body, day, s=source: _statements(json.loads(body), s, tickers, day)

# SEC company_tickers.json: TSM、UMC、ASX。只取台幣本期年度值，排除比較期與美元換算值。
CIKS = {"2330": 1046179, "2303": 1033767, "3711": 1122411}
SEC = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010}.json"
SEC_FIELDS = {
    "Assets": "assets", "Liabilities": "liabilities", "Equity": "equity",
    "Revenue": "revenue", "ProfitLoss": "net_income",
    "CashFlowsFromUsedInOperatingActivities": "operating_cash_flow",
    "CashFlowsFromUsedInInvestingActivities": "investing_cash_flow",
    "CashFlowsFromUsedInFinancingActivities": "financing_cash_flow",
}
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
SERIES = {"DGS10": "us_10y_yield_pct", "DEXTAUS": "twd_per_usd"}


def _companyfacts(payload, ticker, observed):
    cik = CIKS[ticker]
    if int(payload["cik"]) != cik:
        raise ValueError("SEC 公司代碼不符")
    groups = {}
    facts = payload["facts"]["ifrs-full"]
    for tag, metric in SEC_FIELDS.items():
        for item in facts.get(tag, {}).get("units", {}).get("TWD", []):
            year = item.get("fy")
            if (item["form"] not in ("20-F", "20-F/A") or item["end"] != f"{year}-12-31"
                    or (tag not in ("Assets", "Liabilities", "Equity") and
                        item.get("start") != f"{year}-01-01")):
                continue
            # filed 為美國日期，無時分時隔一個台灣日才開放。
            day = (date.fromisoformat(item["filed"]) + timedelta(days=1)).isoformat()
            if day > observed:
                continue
            key = item["end"], day, item["accn"], item["filed"], item["form"]
            fields = groups.setdefault(key, {})
            value = _number(Decimal(str(item["val"])) / 1000)
            if fields.setdefault(_metric(metric), value) != value:
                raise ValueError("同一申報有歧異數值")
    return [_record(ticker, "sec_companyfacts", SEC.format(cik), end, day, fields,
                    accession=accn, filed=filed, form=form, basis="annual", cik=cik)
            for (end, day, accn, filed, form), fields in groups.items()]


def _fred(body, series, start, observed):
    # 公開 CSV 非 ALFRED 歷史版本，禁止把觀測期間當作當時可用的發布日。
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    if reader.fieldnames not in (["observation_date", series], ["DATE", series]):
        raise ValueError("FRED 資料欄不符")
    rows = []
    for row in reader:
        day = _iso(row[reader.fieldnames[0]])
        if start <= day <= observed and row[series] not in (".", ""):
            rows.append(_record(series, "fred", FRED + series, day, observed,
                                {SERIES[series]: _number(row[series])}, basis="snapshot"))
    return rows


def _sec_jobs(tickers):
    for ticker in tickers:
        if ticker in CIKS:
            yield SEC.format(CIKS[ticker]), lambda body, day, t=ticker: _companyfacts(json.loads(body), t, day)


def _fred_jobs(start):
    for series in SERIES:
        yield FRED + series, lambda body, day, s=series: _fred(body, s, start + "-01", day)


def sync(source="all", start="2025-01", tickers=TICKERS, db_path=DEFAULT_DB):
    """start 限制 MOPS、股價與 FRED；SEC 取全部符合條件的年報。每次 HTTP 回應獨立提交。"""
    end = date.fromisoformat(_today())
    if _iso(start + "-01") > end.isoformat() or not set(tickers).issubset(TICKERS):
        raise ValueError("起始月份或公司代號錯誤")
    jobs = {
        "openapi": (_openapi_jobs(tickers), 1), "sec": (_sec_jobs(tickers), 1),
        "fred": (_fred_jobs(start), 1), "mops": (_mops_jobs(tickers, start, end), 1.5),
        "prices": (_price_jobs(tickers, start, end), 3.1),
    }
    return {key: _ingest(jobs[key][0], db_path, jobs[key][1])
            for key in (jobs if source == "all" else [source])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["all", "openapi", "mops", "prices", "sec", "fred"], default="all")
    parser.add_argument("--start", default="2025-01", help="YYYY-MM")
    parser.add_argument("--tickers", nargs="+", choices=TICKERS, default=TICKERS)
    args = parser.parse_args()
    results = sync(args.source, args.start, args.tickers)
    print(results)
    raise SystemExit(int(any(r["errors"] for r in results.values())))
