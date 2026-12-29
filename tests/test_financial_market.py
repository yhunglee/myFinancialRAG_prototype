"""離線檢查 TWSE 快照、歷史版本及查詢界線。"""
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import financial_market as market


class MarketTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "data" / "market.sqlite3"
        self.revenue = {
            "出表日期": "1151217", "資料年月": "11511", "公司代號": "2330",
            "公司名稱": "台積電", "營業收入-當月營收": "1000",
            "營業收入-上月比較增減(%)": "-2.5", "營業收入-去年同月增減(%)": "",
        }
        self.valuation = {
            "Date": "1151229", "Code": "2330", "Name": "台積電",
            "PEratio": "", "PBratio": "7.93", "DividendYield": "0",
        }

    def sync(self, day="2026-12-30"):
        with patch.object(market, "_fetch", side_effect=[[self.revenue], [self.valuation]]), \
             patch.object(market, "_today", return_value=day):
            return market.sync(self.db)

    def test_observation_is_not_report_or_trade_date(self):
        self.assertEqual(self.sync(), {"monthly_revenue": 1, "valuation": 1})
        self.assertEqual(market.lookup(self.db, "2330", "2026-12-29"), [])
        revenue, valuation = market.lookup(self.db, "2330", "2026-12-30")
        self.assertEqual(revenue["period"], "2026-11")
        self.assertEqual(revenue["source_date"], "2026-12-17")
        self.assertEqual(revenue["available_at"], "2026-12-30")
        self.assertEqual(revenue["monthly_revenue_twd_thousands"], 1000)
        self.assertEqual(revenue["mom_pct"], -2.5)
        self.assertIsNone(revenue["yoy_pct"])
        self.assertTrue(revenue["source_url"].endswith("/t187ap05_L"))
        self.assertEqual(valuation["period"], "2026-12-29")
        self.assertIsNone(valuation["pe_ratio"])
        self.assertEqual(valuation["pb_ratio"], 7.93)
        self.assertEqual(valuation["dividend_yield_pct"], 0)
        self.assertEqual(market.lookup(self.db, "2454", "2026-12-30"), [])

    def test_daily_idempotence_and_revisions(self):
        self.sync()
        self.sync()
        self.revenue["營業收入-當月營收"] = "1100"
        self.sync("2026-12-31")
        with sqlite3.connect(self.db) as conn:
            count = conn.execute("SELECT COUNT(*) FROM market_snapshots").fetchone()[0]
        conn.close()
        self.assertEqual(count, 4)
        for day, expected in [("2026-12-30", 1000), ("2027-01-01", 1100)]:
            rows = market.lookup(self.db, "2330", day)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["monthly_revenue_twd_thousands"], expected)

    def test_read_only_empty_and_invalid_date(self):
        self.assertEqual(market.lookup(self.db, "2330", "2026-12-30"), [])
        self.assertFalse(self.db.exists())
        for day in ["2026-02-29", "20261230", "2026-12-31T12:00:00"]:
            with self.assertRaises(ValueError):
                market.lookup(self.db, "2330", day)

    def test_invalid_snapshot_does_not_replace_valid_rows(self):
        self.sync()
        self.revenue["營業收入-當月營收"] = "900"
        for changes in [{"Date": "1160101"}, {"PBratio": "NaN"}, {"Code": ""}]:
            with patch.dict(self.valuation, changes), self.assertRaises(ValueError):
                self.sync()
        rows = market.lookup(self.db, "2330", "2026-12-30")
        self.assertEqual(rows[0]["monthly_revenue_twd_thousands"], 1000)

    def test_single_source_and_empty_response(self):
        with patch.object(market, "_today", return_value="2026-12-30"), \
             patch.object(market, "_fetch", side_effect=[[], [self.revenue]]):
            with self.assertRaises(ValueError):
                market.sync(self.db, "monthly_revenue")
            self.assertEqual(market.sync(self.db, "monthly_revenue"), {"monthly_revenue": 1})
        self.assertEqual(len(market.lookup(self.db, "2330", "2026-12-30")), 1)
