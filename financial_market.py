"""TWSE 上市公司每日觀測快照；可用日採台灣實際下載日，不回推公告日。

python financial_market.py sync [--source monthly_revenue|valuation]
python financial_market.py lookup 2330 --as-of 2026-12-30
"""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3

import requests


DEFAULT_DB = Path(__file__).resolve().parent / ".financial_data" / "market.sqlite3"
SOURCES = {
    "monthly_revenue": "https://openapi.twse.com.tw/v1/opendata/t187ap05_L",
    "valuation": "https://openapi.twse.com.tw/v1/exchangeReport/BWIBBU_ALL",
}


def _today():
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def _fetch(url):
    with requests.get(url, timeout=30) as response:
        response.raise_for_status()
        return json.loads(response.content)


def _roc(value, *, month=False):
    text = str(value)
    if not text.isdecimal() or len(text) != (5 if month else 7):
        raise ValueError(f"無效民國日期：{value}")
    day = date(int(text[:3]) + 1911, int(text[3:5]), 1 if month else int(text[5:]))
    return day.isoformat()[:7] if month else day.isoformat()


def _ratio(value):
    if value in (None, "", "-", "--"):
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("無效比率")
    return result


def _normalize(source, row, observed):
    if not isinstance(row, dict):
        raise ValueError("TWSE 資料列格式錯誤")
    if source == "monthly_revenue":
        ticker, name = row["公司代號"], row["公司名稱"]
        period = _roc(row["資料年月"], month=True)
        source_date = _roc(row["出表日期"])
        metrics = {
            "monthly_revenue_twd_thousands": int(str(row["營業收入-當月營收"])),
            "mom_pct": _ratio(row["營業收入-上月比較增減(%)"]),
            "yoy_pct": _ratio(row["營業收入-去年同月增減(%)"]),
        }
    else:
        ticker, name = row["Code"], row["Name"]
        period = source_date = _roc(row["Date"])
        metrics = {
            "pe_ratio": _ratio(row["PEratio"]),
            "pb_ratio": _ratio(row["PBratio"]),
            "dividend_yield_pct": _ratio(row["DividendYield"]),
        }
    if not isinstance(ticker, str) or not ticker.strip() or not name:
        raise ValueError("缺少公司代號或名稱")
    if period > source_date or source_date > observed:
        raise ValueError(f"{ticker} 資料期間、來源日期或觀測日期不一致")
    return {
        "ticker": ticker.strip(), "company": name, "source": source,
        "source_url": SOURCES[source], "period": period, "source_date": source_date,
        "available_at": observed, **metrics,
    }


def sync(db_path=DEFAULT_DB, source="all") -> dict[str, int]:
    """整批驗證後才寫入；同一天重抓保留當日最後版本，跨日不覆寫。"""
    records = []
    counts = {}
    for key in SOURCES if source == "all" else [source]:
        rows = _fetch(SOURCES[key])
        observed = _today()
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{key} 未取得有效資料")
        seen = set()
        for row in rows:
            try:
                fact = _normalize(key, row, observed)
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"{key} 第 {len(seen) + 1} 筆格式錯誤：{exc}") from exc
            ticker = fact["ticker"]
            if ticker in seen:
                raise ValueError(f"{key} 重複代號：{ticker}")
            seen.add(ticker)
            records.append((ticker, key, observed, json.dumps(fact, ensure_ascii=False),
                            json.dumps(row, ensure_ascii=False)))
        counts[key] = len(seen)

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS market_snapshots (
            ticker TEXT NOT NULL, source TEXT NOT NULL, available_at TEXT NOT NULL,
            fact TEXT NOT NULL, raw_json TEXT NOT NULL,
            PRIMARY KEY (ticker, source, available_at))""")
        conn.executemany("""INSERT INTO market_snapshots
            (ticker, source, available_at, fact, raw_json) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(ticker, source, available_at) DO UPDATE SET
            fact = excluded.fact, raw_json = excluded.raw_json""", records)
    return counts


def lookup(db_path, ticker, as_of) -> list[dict]:
    """各來源取截至 as_of（台灣日末，YYYY-MM-DD）最近一次觀測；不連網。"""
    if date.fromisoformat(as_of).isoformat() != as_of:
        raise ValueError("as_of 須為 YYYY-MM-DD")
    path = Path(db_path)
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='market_snapshots'").fetchone():
            return []
        rows = conn.execute("""SELECT fact FROM (
                SELECT fact, source, ROW_NUMBER() OVER (
                    PARTITION BY source ORDER BY available_at DESC
                ) AS rank FROM market_snapshots
                WHERE ticker = ? AND available_at <= ?
            ) WHERE rank = 1 ORDER BY source""", (str(ticker), as_of))
        return [json.loads(row[0]) for row in rows]


def main():
    parser = argparse.ArgumentParser(description="TWSE 上市公司月營收與估值觀測快照")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="command", required=True)
    refresh = commands.add_parser("sync", help="下載並寫入快照")
    refresh.add_argument("--source", choices=["all", *SOURCES], default="all")
    query = commands.add_parser("lookup", help="離線查詢各來源最後可用快照")
    query.add_argument("ticker")
    query.add_argument("--as-of", required=True, metavar="YYYY-MM-DD")
    args = parser.parse_args()
    try:
        if args.command == "sync":
            result = sync(args.db, args.source)
        else:
            result = lookup(args.db, args.ticker, args.as_of)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
