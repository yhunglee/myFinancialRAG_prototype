"""固定 Graph 輸出格式；不需模型、資料庫或本機封存檔。"""
import json
import unittest
from collections import Counter
from decimal import localcontext
from pathlib import Path

from RAGAS_folder.finance_check import evaluate


def filing(ticker, page=1):
    return dict(ticker=ticker, year=2025, quarter="Q1", kind="release", page=page,
                file_name=f"{ticker}.txt", source=f"https://example.org/{ticker}",
                published="2025-04-01")


class FinanceCheckTest(unittest.TestCase):
    def setUp(self):
        tickers = ["2454", "2330"]
        self.row = dict(category="peer_comparison", tickers=tickers, periods=["2025Q1"],
                        tool="calculator", as_of="2025-04-01",
                        evidence=[dict(url=f"raw/{t}.txt", available_at="2025-04-01") for t in tickers],
                        expected=dict(kind="numeric", operation="difference", value=-30.5,
                                      unit="個百分點", abs_tol=0, operands=[
                            dict(ticker=t, period="2025Q1", metric="op_margin", value=v,
                                 unit="%", evidence_index=i)
                            for i, (t, v) in enumerate(zip(tickers, [15, 45.5]))]))
        self.result = dict(sufficient=True, mentioned_number=True,
                           contexts=[dict(metadata=filing(t), text="Revenue growth.") for t in tickers],
                           answer="2330 較高，差額（前列減後列）：-30.5 個百分點。\n"
                                  "[2454 2025Q1 營業利益率](https://example.org/2454)：15 %\n"
                                  "[2330 2025Q1 營業利益率](https://example.org/2330)：45.5 %")

    def test_equal_peers_use_graph_heading(self):
        self.row['expected']['operands'][1]['value'] = 15
        self.row['expected']['value'] = 0
        tie = self.result['answer'].replace('45.5 %', '15 %').replace('-30.5', '0')
        self.check(True, answer=tie.replace('2330 較高', '兩者相同'))
        self.check(False, answer=tie)

    def check(self, passed, **changes):
        report = evaluate(self.row, {**self.result, **changes})
        json.dumps(report, allow_nan=False)
        self.assertIs(report["passed"], passed, report)
        self.assertTrue(report["reason"])
        return report

    def reject_edits(self, edits):
        for before, after in edits:
            with self.subTest(before=before, after=after):
                self.assertIn(before, self.result["answer"])
                self.check(False, answer=self.result["answer"].replace(before, after, 1))

    def test_signed_difference_and_winner(self):
        self.check(True)
        self.reject_edits([("2330 較高", "2454 較高"), ("較高", "較低"), ("2330 較高，", ""),
                           ("前列減後列", "後列減前列"), ("-30.5", "30.5"), ("個百分點", "%"),
                           ("15 %", "15 倍"), ("15 %", "16 %"), ("營業利益率", "毛利率"),
                           ("2025Q1", "2024Q1"), ("org/2454", "org/2330")])
        head, a, b = self.result["answer"].splitlines()
        for lines in [(head, b, a), (head, a), (head, a, b, a), (a, b)]:
            self.check(False, answer="\n".join(lines))

    def test_independent_recalculation(self):
        self.row["expected"]["value"] = -31.5
        self.check(False, answer=self.result["answer"].replace("-30.5", "-31.5"))

    def test_lookup_currency_scale_and_first_line(self):
        self.row.update(category="numeric_lookup", tool="filing")
        gold = self.row["expected"]
        gold.update(operation="value", value=123456, unit="新台幣百萬元", operands=gold["operands"][:1])
        gold["operands"][0].update(metric="net", value=123456, unit=gold["unit"])
        self.result["answer"] = ("淨利：123456 新台幣百萬元。\n"
                                 "[2454 2025Q1 淨利](https://example.org/2454)：123456 新台幣百萬元")
        with localcontext() as ctx:
            ctx.prec = 3
            self.check(True)
            self.assertEqual(ctx.prec, 3)
        self.reject_edits([("新台幣", "美元"), ("百萬元", "千元"), ("123456", "123457"),
                           ("123456", "NaN"), ("123456", "0，另有123456")])

    def test_quote_same_context_only(self):
        self.row.update(category="earnings_call", expected=dict(kind="attribution"), tool="filing",
                        tickers=["2454"], evidence=self.row["evidence"][:1])
        self.result["answer"] = "營收成長。\n\n[2454 2025Q1 p.1](https://example.org/2454)：「Revenue growth.」"
        self.result["contexts"][0]["text"] = "Revenue\n growth."
        self.check(True)
        self.reject_edits([("p.1", "p.2"), ("org/2454", "org/2330"), ("growth", "Growth"),
                           ("2025Q1", "2025Q2"), ("growth.", "growth!"), ("Revenue growth.", "")])
        for key in ("ticker", "file_name", "kind", "year", "quarter", "page", "published", "source"):
            with self.subTest(key=key):
                self.check(False, contexts=[dict(metadata={**filing("2454"), key: "wrong"},
                                                 text="Revenue growth."), self.result["contexts"][1]])
        self.result["contexts"][0]["text"] = "Unrelated"
        self.check(False)

    def test_cutoff_and_row_identity(self):
        self.check(False, as_of="2025-04-02")
        self.row["as_of"] = "2025-03-31"
        self.check(False)

    def test_quote_is_not_semantic_grading(self):
        self.row.update(category="earnings_call", expected=dict(kind="attribution"), tool="filing",
                        tickers=["2454"], evidence=[dict(self.row["evidence"][0], page=2)])
        answer = "不評語意。\n\n[2454 2025Q1 p.1](https://example.org/2454)：「Revenue growth.」"
        self.assertIs(self.check(True, answer=answer)["gold_page_match"], False)

    def test_refusal_error_missing_data(self):
        for changes in (dict(sufficient=False), dict(error="timeout"), dict(answer=""),
                        dict(contexts=[]), dict(contexts=None), dict(answer=None)):
            self.check(False, **changes)


class ArchiveTest(unittest.TestCase):
    def test_p20b_financial(self):
        root = Path(__file__).resolve().parents[1] / ".financial_data"
        folder = root / "gold-runs" / "matrix-p20b-financial"
        if not folder.is_dir():
            self.skipTest("無本機 p20b 封存資料")
        rows = json.loads((root / "gold300.json").read_bytes())
        counts = Counter()
        for row in rows:
            if row["refuse"]:
                continue
            key = row["id"]
            result = json.loads((folder / f"{key}.json").read_bytes())
            report = evaluate(row, result)
            counts[report["reason"]] += 1
            if row["expected"]["kind"] == "numeric":
                self.assertTrue(report["passed"], (key, report))
                # 保留原始引證、舊分數等欄位，只竄改首行數值。
                first, rest = result["answer"].split("\n", 1)
                label, amount = first.split("：")
                result["answer"] = f"{label}：999999999 {amount.split()[-1]}\n{rest}"
                self.assertFalse(evaluate(row, result)["passed"], key)
            if key == "F245":  # 全形逗號變成半形，不算逐字一致。
                self.assertEqual(report["reason"], "quote_not_exact")
        self.assertEqual(counts, dict(numeric_verified=200, quote_verified=43,
                                      insufficient=6, quote_not_exact=1))
