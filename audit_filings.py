"""查驗已匯入的真實季度資料、可見日期與原文金額；不呼叫生成模型。"""
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import re

from filing_store import ROOT, open_store, pages
from filing_views import Snapshot
from financial_facts import extract_fact


def audit():
    store = open_store()
    view = Snapshot(store)
    rows = view.get(include=['metadatas'])['metadatas']
    print('visible', len(view.revisions), 'chunks', len(rows), Counter(m['kind'] for m in rows))
    results = []
    for doc in json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8')):
        ticker, period = doc['ticker'], doc['period']
        found = view.get(where={'source': doc['url']}, include=['documents', 'metadatas'])
        metas = found['metadatas']
        if not metas or any((m['ticker'], str(m['year']) + m['quarter']) != (ticker, period) for m in metas):
            raise ValueError(doc['path'])
        revision = metas[0]['revision']
        published = doc['published']
        if published:
            before = (date.fromisoformat(published) - timedelta(days=1)).isoformat()
            visible = revision in store.visible(published) and revision not in store.visible(before)
        else:
            visible = revision not in store.visible('2099-12-31')
        row = dict(ticker=ticker, period=period, kind=doc['kind'], url=doc['url'], published=published,
                   chunks=len(metas), date_check=visible)
        if doc['kind'] == 'earnings':
            item = dict(company=ticker, topic='營收', period=period, metadata=metas, retrieved_contexts=found['documents'])
            fact = extract_fact(item, ticker + '.TW')
            # 直接核對原始檔第一段金額，不從正規化表格反推標準答案。
            path = Path(doc['path'])
            text = path.read_text(encoding='utf-8') if path.suffix == '.txt' else pages(path.read_bytes())[0]
            raw = re.search(r'revenue\s+of\s+NT\$\s*([\d,.]+)\s+(billion|million)', text, re.I)
            ok = bool(fact and raw and fact['currency'] == 'TWD' and fact['unit'] == raw[2].lower()
                      and Decimal(fact['value']) == Decimal(raw[1].replace(',', '')))
            row.update(revenue_check=ok, value=fact and fact['value'], unit=fact and fact['unit'])
            if not ok:
                print('unverified', ticker, period, ' '.join(text.split())[:640])
        results.append(row)
    (ROOT / 'audit.json').write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding='utf-8')
    print('dates', Counter(r['date_check'] for r in results), 'revenue', Counter(r['revenue_check'] for r in results if 'revenue_check' in r))
    return int(not results or any(not r['date_check'] or not r.get('revenue_check', True) for r in results))


if __name__ == '__main__':
    raise SystemExit(audit())
