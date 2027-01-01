"""本機唯讀健檢。不要呼叫會自動建立空庫的正式入口。"""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3


CHECKS={
    'filings.sqlite3':'SELECT count(DISTINCT slot) FROM filings WHERE parts>0',
    'market.sqlite3':'SELECT count(*) FROM market_snapshots',
    'chroma/chroma.sqlite3':"SELECT count(*) FROM collections WHERE name='filings_v1'",
}


def inspect(root):
    checks={}
    errors=[]
    for name,query in CHECKS.items():
        path=root/name
        try:
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
                db.execute('PRAGMA query_only=ON')
                if db.execute('PRAGMA quick_check(1)').fetchone()!=('ok',):
                    raise ValueError('資料庫完整性檢查失敗')
                count=db.execute(query).fetchone()[0]
                if not count:
                    raise ValueError('未找到資料或指定集合')
                checks[name]=count
                if name=='market.sqlite3':
                    checks['market_last_observed']=db.execute('SELECT max(available_at) FROM market_snapshots').fetchone()[0]
                if name=='filings.sqlite3':
                    checks['undated_versions']=db.execute('SELECT count(*) FROM filings WHERE published IS NULL').fetchone()[0]
        except (ValueError,sqlite3.Error,OSError) as exc:
            errors.append(f'{name}: {exc}')
    try:
        rows=json.loads((root/'gold300.json').read_bytes())
        ids=[row['id'] for row in rows]
        categories=Counter(row['category'] for row in rows)
        expected=['earnings_call','numeric_lookup','peer_comparison','cross_quarter','calculation','refusal']
        if sorted(ids)!=[f'F{i:03}' for i in range(1,301)] or categories!={k:50 for k in expected}:
            raise ValueError('題號重複、缺漏或分布異常')
        checks['categories']=dict(categories)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        errors.append(f'gold300.json: {exc}')
    return dict(checks=checks,errors=errors)


if __name__=='__main__':
    result=inspect(Path(__file__).resolve().parent/'.financial_data')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(int(bool(result['errors'])))
