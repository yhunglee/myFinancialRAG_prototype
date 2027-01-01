import json
import sqlite3
from research_health import inspect


def test_missing_stays_missing(tmp_path):
    assert len(inspect(tmp_path)['errors'])==4
    assert not list(tmp_path.iterdir())


def test_invalid_inputs(tmp_path):
    (tmp_path/'filings.sqlite3').write_bytes(b'not a database')
    (tmp_path/'gold300.json').write_text(json.dumps([dict(id='F001',category='refusal')]*300))
    with sqlite3.connect(tmp_path/'market.sqlite3') as db:
        db.execute('CREATE TABLE market_snapshots(available_at TEXT)')
        db.execute("INSERT INTO market_snapshots VALUES('2025-03-01')")
    db.close()
    result=inspect(tmp_path)
    assert len(result['errors'])==3
    assert result['checks']['market_last_observed']=='2025-03-01'
