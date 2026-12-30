"""以核對過的 iXBRL 建立 SQLite 單季事實庫；不將第四季全年數當單季。"""
from contextlib import closing
import json
import sqlite3
from hashlib import sha256
from pathlib import Path

from issuer_filings import ROOT, parse, revenue, quarterly, targets, source

DB = ROOT.parent / 'issuer_facts.sqlite3'


def publish():
    records = json.loads((ROOT.parent / 'issuers.json').read_text(encoding='utf-8'))
    if [(r['ticker'], r['period']) for r in records] != list(targets()):
        raise ValueError('公司及期間清單不完整')
    prepared = []
    totals = {}
    for r in records:
        t, p = r['ticker'], r['period']
        raw = (ROOT / f'{t}_{p}.html').read_bytes()
        if sha256(raw).hexdigest() != r['raw_sha256'] or r['url'] != source(t,p):
            raise ValueError('來源版本不符')
        doc, tables = parse(raw,t,p)
        ytd, direct = revenue(doc,tables[1],t,p)
        prev = p[:5] + str(int(p[-1])-1)
        fact = quarterly(ytd,direct,totals.get((t,prev)),p)
        totals[t,p] = ytd
        if fact != r['revenue_quarter']:
            raise ValueError(f'{t}/{p} 金額不一致')
        prepared.append((t,p,fact['twd_thousands'],r['url'],source(t,prev) if p.endswith('Q4') else None,
                         r['raw_sha256'],None))
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS revenues(ticker TEXT, period TEXT, thousands INTEGER, url TEXT, prior TEXT, digest TEXT, published TEXT, PRIMARY KEY(ticker,period))')
        db.execute('DELETE FROM revenues')
        db.executemany('INSERT INTO revenues VALUES(?,?,?,?,?,?,?)',prepared)
        print(db.execute('SELECT ticker,count(*),min(period),max(period) FROM revenues GROUP BY ticker').fetchall())


def lookup(ticker,period,as_of=None):
    if not DB.exists():
        return None
    with closing(sqlite3.connect(DB.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return db.execute('SELECT thousands,url,prior FROM revenues WHERE ticker=? AND period=? AND (? IS NULL OR published<=?)',
                          (ticker,period,as_of,as_of)).fetchone()


if __name__ == '__main__':
    publish()
