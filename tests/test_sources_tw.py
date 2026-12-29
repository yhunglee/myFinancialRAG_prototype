from unittest import TestCase
from unittest.mock import patch

from sources_tw import catalog, collect, extract, verify


class SourceTests(TestCase):
    def test_catalog(self):
        rows = list(catalog())
        self.assertEqual(48, len(rows))
        self.assertEqual(48, len({url for _, _, _, url in rows}))
        self.assertEqual(
            {(t, f"{y}Q{q}", k) for t in ("2330", "2454") for y in range(2023, 2026)
             for q in range(1, 5) for k in ("earnings", "transcript")},
            {(t, p, k) for t, p, k, _ in rows},
        )

    def test_period_comes_from_body_not_filename(self):
        text = ("a4q24e_withguidancexfinal.htm TSMC Reports Fourth Quarter EPS of NT$9.21 "
                "HSINCHU, Taiwan, R.O.C., Jan. 18, 2024 -- TSMC today announced consolidated "
                "revenue for the fourth quarter ended December 31, 2023.")
        self.assertEqual(verify("2330", "2023Q4", "earnings", text), "2024-01-18")
        with self.assertRaises(ValueError):
            verify("2330", "2024Q4", "earnings", text)

    def test_comparison_period_is_not_title(self):
        text = "February 4, 2026 1 4Q25 MediaTek Inc. Reports Fourth-Quarter revenue vs 4Q24"
        self.assertEqual(verify("2454", "2025Q4", "earnings", text), "2026-02-04")
        with self.assertRaises(ValueError):
            verify("2454", "2024Q4", "earnings", text)

    def test_call_date_is_not_publication_date(self):
        text = "MediaTek 4Q25 Earnings Call Wednesday, February 4, 2026 PREPARED REMARKS"
        self.assertIsNone(verify("2454", "2025Q4", "transcript", text))
        for t, p, k in [("2330", "2025Q4", "transcript"), ("2454", "2025Q3", "transcript"),
                        ("2454", "2025Q4", "earnings")]:
            with self.assertRaises(ValueError):
                verify(t, p, k, text)

    def test_mislabeled_2023q3_link(self):
        text = "MediaTek 3Q24 Earnings Call Wednesday, October 30, 2024 PREPARED REMARKS"
        with self.assertRaises(ValueError):
            verify("2454", "2023Q3", "transcript", text)

    def test_tsmc_call(self):
        text = ("LSEG STREETEVENTS EDITED TRANSCRIPT 2330.TW - Q4 2025 Taiwan "
                "Semiconductor Manufacturing Co Ltd Earnings Call")
        self.assertIsNone(verify("2330", "2025Q4", "transcript", text))
        with self.assertRaises(ValueError):
            verify("2330", "2024Q4", "transcript", text)

    def test_pdf_header(self):
        with self.assertRaises(ValueError):
            extract(b"<html>Access Denied</html>", False)

    def test_stop_at_first_denial(self):
        items = [item for item in catalog() if item[0] == "2330" and item[2] == "transcript"]
        with (patch("sources_tw.ROOT") as root, patch("sources_tw.time.sleep"),
              patch("sources_tw.catalog", return_value=items),
              patch("sources_tw.requests.Session") as session):
            root.__truediv__.return_value.__truediv__.return_value.is_file.return_value = False
            get = session.return_value.__enter__.return_value.get
            get.return_value.status_code = 403
            self.assertEqual(collect(), [])
            get.assert_not_called()
            self.assertEqual(collect(tsmc_transcripts=True), [])
            get.assert_called_once_with(items[0][3], timeout=30, allow_redirects=False)

    def test_challenge_rejected(self):
        with self.assertRaises(ValueError):
            verify("2330", "2024Q1", "earnings", "Just a moment...")
