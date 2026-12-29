import unittest

from financial_facts import extract_fact
from management_analysis import management


TICKER = "2330.TW"
ISSUE, TARGET = "2025Q4", "2026Q1"
GUIDE = "We expect 1Q26 revenue to be between NT$10 billion and NT$12 billion."


def chunk(text, period, index, **extra):
    return text, dict(ticker="2330", year=int(period[:4]), quarter=period[4:], chunk_index=index, **extra)


def report(statement, actual="Revenue was NT$11,000 million in 1Q26.", metric="revenue",
           mutate=None, **extra):
    doc, meta = chunk(actual, TARGET, 9)
    item = dict(company=TICKER, period=TARGET, topic=metric, retrieved_contexts=[doc], metadata=[meta])
    fact = extract_fact(item, TICKER)
    if mutate:
        mutate(fact)
    sources = {ISSUE: [chunk(statement, ISSUE, 4, **extra)], TARGET: [(doc, meta)]}
    lines, missing = management(TICKER, [ISSUE, TARGET], sources, {TARGET: {metric: fact}})
    return "\n".join(lines), "、".join(missing)


class ManagementTest(unittest.TestCase):
    def test_range_and_citations(self):
        for value, verdict in [(9999, "低於"), (10000, "符合"), (11000, "符合"),
                               (12000, "符合"), (12001, "高於")]:
            text, _ = report(GUIDE, f"Revenue was NT${value} million in 1Q26.")
            for expected in (GUIDE, verdict, str(value), "2330.TW 2025Q4，chunk 4", "2330.TW 2026Q1，chunk 9"):
                self.assertIn(expected, text)

    def test_commentary_and_guidance_headers(self):
        text, _ = report("Management Commentary: Investment remains disciplined.\n"
                         "2026Q1 Guidance:\nRevenue: NT$10 to 12 billion.\n"
                         "Risks include tighter capacity.")
        self.assertIn("Investment remains disciplined", text)
        self.assertIn("符合", text)
        self.assertIn("tighter capacity", text)
        self.assertNotIn("法說會", text)

    def test_withdrawal_prevents_comparison(self):
        text, missing = report(GUIDE + " We are withdrawing guidance.")
        self.assertNotIn("符合", text)
        self.assertIn("是否仍有效", missing)

    def test_margin_and_quarter_rollover(self):
        for statement in ("We expect gross margin of 50% to 52% next quarter.",
                          "本公司預估2026年第一季毛利率為50%至52%。",
                          "For the first quarter of 2026, we expect gross margin to be 52%.",
                          "2026Q1 gross margin guidance: 50–52%."):
            text, _ = report(statement, "Gross margin was 52.1% in 1Q26.", "gross_margin")
            self.assertIn("高於", text, statement)

    def test_chinese_units(self):
        self.assertIn("符合", report("公司預期下季營收介於新台幣100至120億元。")[0])

    def test_transcript_roles_and_chronology(self):
        call = ("Analyst: We expect revenue to rise. Can you confirm?\n"
                "Analyst: Risks include bankruptcy.\n"
                "CFO: " + GUIDE + " We are exposed to currency risk.\n"
                "CEO: Demand remains strong.")
        text, _ = report(call, "Risks include supply disruption.\nRevenue was NT$11 billion in 1Q26.",
                         document_type="earnings_call_transcript")
        self.assertIn("法說會", text)
        self.assertIn("Demand remains strong", text)
        self.assertNotIn("bankruptcy", text)
        self.assertNotIn("to rise", text)
        self.assertLess(text.index("currency risk"), text.index("supply disruption"))
        self.assertIn("符合", text)

    def test_qualitative_and_disclosures_not_forecasts(self):
        text, missing = report("We expect demand to improve. 公司面臨匯率風險。")
        self.assertIn("improve", text)
        self.assertIn("匯率風險", text)
        self.assertIn("實績", missing)
        self.assertNotIn("符合", text)

    def test_ambiguous_or_unsupported_guidance(self):
        for line in ("We expect revenue to be NT$10 billion.",
                     "We expect full year 2026 revenue to be NT$10 billion.",
                     "We do not expect 1Q26 revenue to be NT$10 billion.",
                     "Analysts expect 1Q26 revenue to be NT$10 billion.",
                     "We expect 1Q26 revenue growth of 10%.",
                     "We expect 1Q26 segment revenue of NT$10 billion.",
                     "We expect 1Q26 revenue to increase by NT$10 billion.",
                     "We expect 1Q26 revenue of NT$10 billion, versus 4Q25.",
                     GUIDE.replace("1Q26", "4Q25"), GUIDE.replace("1Q26", "1Q25"),
                     GUIDE.replace("1Q26", "2Q26"), GUIDE.replace("NT$12", "US$12"),
                     GUIDE.replace("NT$12", "NT$9"), GUIDE.replace("NT$", "US$"),
                     GUIDE.replace("NT$", "$"), GUIDE.replace(" billion", ""),
                     GUIDE + " " + GUIDE.replace("12", "15")):
            text, missing = report(line)
            self.assertNotRegex(text, "高於|符合|低於", line)
            self.assertIn("實績", missing, line)

    def test_mismatched_fact(self):
        for fields in (dict(period=ISSUE), dict(metric="net_income"), dict(ticker="2454.TW"),
                       dict(currency="USD"), dict(unit="per_share"), dict(source=None)):
            text, _ = report(GUIDE, mutate=lambda fact: fact.update(fields))
            self.assertNotRegex(text, "高於|符合|低於")

    def test_empty_and_duplicate_sources(self):
        lines, missing = management(TICKER, [ISSUE], {}, {})
        self.assertTrue(any("風險" in s for s in missing))
        self.assertTrue(any("展望" in s for s in missing))
        self.assertEqual(report(GUIDE + " " + GUIDE)[0].count(GUIDE), 1)

    def test_role_headings_and_withdrawal(self):
        text, missing = report("Earnings Call Transcript\nJane Doe - Analyst\n" + GUIDE +
                               "\nJohn Smith - CEO\nWe are withdrawing guidance.\nWe saw stronger sales.")
        self.assertNotIn(GUIDE, text)
        self.assertIn("withdrawing guidance", text)
        self.assertIn("stronger sales", text)
        self.assertIn(ISSUE + " 管理層展望", missing)

    def test_no_partial_ranges_or_wrong_metric(self):
        for line in ("We expect 1Q26 revenue between NT$11 billion.",
                     "We expect 1Q26 revenue of NT$11 billion and NT$15 billion.",
                     "We expect 1Q26 revenue to be NT$11 billion +/- 5%.",
                     "We expect 1Q26 gross margin of NT$11 billion.",
                     "We expect 1Q26 operating margin of 11%.",
                     "We expect 1Q26 revenue of 11%."):
            text, _ = report(line)
            self.assertNotRegex(text, "高於|符合|低於", line)

    def test_actual_needs_source_verification(self):
        for mutate in (lambda f: f.update(value="100"), lambda f: f["source"].update(chunk_index=10)):
            self.assertNotRegex(report(GUIDE, mutate=mutate)[0], "高於|符合|低於")

    def test_explicit_target_and_scale(self):
        text, _ = report("Guidance for Q1 2026: revenue of US$1.2 to 1.3 billion.",
                         "Revenue was US$1,100 million in 1Q26.")
        self.assertIn("低於", text)
        self.assertIn("百萬美元", text)