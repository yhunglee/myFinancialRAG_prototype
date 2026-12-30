from datetime import date
import sqlite3

import pytest
import external_finance as ef


def test_cutoff_and_revisions(tmp_path):
    db = tmp_path / "new.sqlite3"
    assert ef.lookup("2330", "2025-01-01", db) == []
    assert not db.exists()
    with pytest.raises(ValueError):
        ef.lookup("2330", "20250101", db)
    rows = [ef._record("2330", "sample", "https://example.org", "2024-12-31", day,
                       {"value": value}) for day, value in [("2025-02-01", 1), ("2025-03-01", 2)]]
    ef._save(db, rows)
    ef._save(db, rows)
    assert not ef.lookup("2330", "2025-01-31", db)
    assert not ef.lookup("2454", "2025-03-01", db)
    assert ef.lookup(2330, "2025-02-01", db) == rows[:1]
    assert ef.lookup("2330", "2025-03-01", db) == rows[1:]
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM observations").fetchone()[0] == 2


def test_prices(tmp_path):
    payload = {"stat": "OK", "title": "114年01月 2330 台積電", "date": "20250101",
               "fields": ["日期", "成交股數", "開盤價", "最高價", "最低價", "收盤價"],
               "data": [["114/01/02", "45,045,125", "1,070", "1,075", "1,055", "1,065"],
                        ["114/01/03", "2", "5", "6", "4", "5"]]}
    rows = ef._prices(payload, "2330", "20250101", "https://example.org", "2025-01-03")
    db = tmp_path / "prices.sqlite3"
    ef._save(db, rows)
    assert ef.lookup("2330", "2025-01-02", db)[0]["fields"]["close_twd"] == 1065
    assert ef.lookup("2330", "2025-01-03", db)[0]["period"] == "2025-01-03"
    assert len(ef.lookup("2330", "2025-01-03", db, history=True)) == 2
    with pytest.raises(ValueError):
        ef._prices(payload, "2454", "20250101", "url", "2025-01-03")
