"""以 24 個已核對季度測量同公司同季內的向量命中與補列效果。"""
import csv
from datetime import date, timedelta
from decimal import Decimal
import json
from statistics import median
from time import perf_counter

from filing_store import ROOT, open_store
from filing_views import Snapshot
from financial_facts import extract_fact


def main():
    data = json.loads((ROOT / 'audit.json').read_text(encoding='utf-8'))
    rows = [r for r in data if r['kind'] == 'earnings']
    expected = {(t, f'{y}Q{q}') for t in ('2330', '2454') for y in range(2023, 2026) for q in range(1, 5)}
    if (len(rows) != len(expected) or {(r['ticker'], r['period']) for r in rows} != expected
            or not all(r['revenue_check'] and r['date_check'] and r['published'] for r in rows)):
        raise ValueError('請先執行 audit_filings.py 並核實 24 份新聞稿及日期')
    store = open_store(write=True)
    names = {'2330': '台積電', '2454': '聯發科'}
    questions = [f"{names[r['ticker']]} {r['period']} 營收是多少？" for r in rows]
    vectors = store.encode(questions)
    report = []
    for mode in ('before', 'published', 'latest'):
        for k in ((5,) if mode != 'latest' else (5, 10, 20)):
            for hybrid in (False, True):
                batch = []
                for row, question, vector in zip(rows, questions, vectors, strict=True):
                    t, period = row['ticker'], row['period']
                    day = date.fromisoformat(row['published'])
                    cutoff = None if mode == 'latest' else (day - timedelta(days=int(mode == 'before'))).isoformat()
                    view = Snapshot(store, cutoff)
                    where = {'$and': [{'ticker': t}, {'year': int(period[:4])}, {'quarter': period[4:]}]}
                    task = dict(company=names[t], period=period, topic='營收')
                    start = perf_counter()
                    out = view.query(query_embeddings=[vector], where=where, n_results=k)
                    docs, metas = out['documents'][0], out['metadatas'][0]
                    n = len(docs)
                    if hybrid:
                        docs, metas = view.augment(task, where, docs, metas)
                    fact = extract_fact(dict(task, metadata=metas, retrieved_contexts=docs), t + '.TW')
                    elapsed = round(1000 * (perf_counter() - start), 3)
                    leak = any(cutoff and (not m['published'] or m['published'] > cutoff) for m in metas)
                    source = metas[fact['source']['context_index']]['source'] if fact else ''
                    ok = bool(fact and fact['currency'] == 'TWD' and fact['unit'] == row['unit']
                              and Decimal(fact['value']) == Decimal(row['value'])
                              and fact['source']['original_text'] in docs[fact['source']['context_index']])
                    passed = (not docs and not fact) if mode == 'before' else ok
                    batch.append(dict(mode=mode, cutoff=cutoff, top_k=k, hybrid=hybrid, question=question,
                                      added=len(docs)-n, returned=len(docs), passed=passed and not leak,
                                      leaked=bool(leak), value=fact and fact['value'], unit=fact and fact['unit'],
                                      source=source, reference_url=row['url'], ms=elapsed))
                report.extend(batch)
                print(mode, k, hybrid, sum(x['passed'] for x in batch), '/', len(batch),
                      'leaks', sum(x['leaked'] for x in batch), 'median ms', round(median(x['ms'] for x in batch), 2))
    with (ROOT / 'release-benchmark.csv').open('w', encoding='utf-8-sig', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=list(report[0]))
        writer.writeheader()
        writer.writerows(report)
    return int(any(r['leaked'] or (r['hybrid'] and not r['passed']) for r in report))


if __name__ == '__main__':
    raise SystemExit(main())
