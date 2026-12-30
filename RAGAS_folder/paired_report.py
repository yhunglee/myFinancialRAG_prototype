"""同題配對，無有效分數時不填零。"""
from collections import Counter
import csv
import json
from pathlib import Path
from statistics import mean, median
from math import ceil, isfinite
import sys
from RAGAS_folder.score_graph import ROOT, FIELDS, sample


def read(folder, row):
    path=folder/(row['id']+'.json')
    if not path.exists():
        return None
    answer=json.loads(path.read_bytes())
    data=sample(row,answer)
    score=folder/'ragas-v1'/path.name
    answer['scores']={}
    if data and score.exists():
        from hashlib import sha256
        record=json.loads(score.read_bytes())
        if record['key']!=sha256(json.dumps(data,ensure_ascii=False).encode()).hexdigest():
            raise ValueError('評估輸入已變更')
        answer['scores']=record['scores']
    return answer


def compare(before, after, rows):
    if before.resolve()==after.resolve() or not before.is_dir() or not after.is_dir():
        raise ValueError('需兩組不同實驗')
    if len({r['id'] for r in rows})!=len(rows):
        raise ValueError('重複題號')
    counts=Counter()
    pairs=[]
    for row in rows:
        left,right=read(before,row),read(after,row)
        for side,record in [('before',left),('after',right)]:
            counts[side+('_pending' if record is None else '_error' if 'error' in record else '_answered')]+=1
        if any(not x or 'error' in x for x in (left,right)):
            continue
        pairs.append((row,left,right))
    print(counts,'paired',len(pairs))
    for category in ['all',*dict.fromkeys(row['category'] for row in rows)]:
        subset=[(a,b) for r,a,b in pairs if category in ('all',r['category'])]
        if not subset:
            continue
        for metric in ['seconds','refusal_signal','mentioned_number',*FIELDS]:
            def get(x):
                return x['scores'].get(metric) if metric in FIELDS else x.get(metric)
            valid=[(get(a),get(b)) for a,b in subset if all(get(x) is not None and isfinite(get(x)) for x in (a,b))]
            if not valid:
                continue
            l,r=zip(*valid)
            for key,fn in ([('p50_seconds',median),('p95_seconds',lambda x:sorted(x)[ceil(len(x)*.95)-1])] if metric=='seconds' else [(metric,mean)]):
                yield [category,key,len(valid),fn(l),fn(r),fn(r)-fn(l)]


if __name__=='__main__':
    before,after=[ROOT/'gold-runs'/arg for arg in sys.argv[1:]]
    rows=json.loads((ROOT/'gold300.json').read_bytes())
    report=list(compare(before,after,rows))
    with (after/('paired-'+before.name+'.csv')).open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.writer(file)
        writer.writerow(['category','metric','paired_n','before','after','delta'])
        writer.writerows(report)
    print([line for line in report if line[0]=='all'])
