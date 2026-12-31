"""按共同題號比較輸出訊號、實際檢索與本機推理用量；缺失不是零。"""
import csv
import json
from math import ceil
from statistics import mean, median
from pathlib import Path
from bench_attribution import hit
from filing_store import ROOT


def summary(records):
    valid=[r for r in records if 'error' not in r]
    times=sorted(r['seconds'] for r in valid)
    if not valid:
        return dict(answered=0,errors=len(records))
    out=dict(answered=len(valid),errors=len(records)-len(valid),p50=median(times),p95=times[ceil(.95*len(times))-1],
             chroma_reads=sum(r['chroma_reads'] for r in valid),
             sampled_device_peak_mib=max((r['peak_device_mib'] for r in valid if r['peak_device_mib'] is not None),default=None))
    calls=[u for r in records for u in r['usage']]
    out['completed_llm_calls']=len(calls)
    for field in ('completion_tokens','prompt_tokens'):
        out[field]=sum(u[field] for u in calls) if all(u.get(field) is not None for u in calls) else None
    for field in ('mentioned_number','refusal_signal','retrieved_quote','quoted_in_answer'):
        vals=[r[field] for r in valid if r.get(field) is not None]
        out[field+'_n']=len(vals)
        out[field]=mean(vals) if vals else None
    return out


def main(label):
    suite=json.loads((ROOT/'gold300.json').read_bytes())
    urls={d['path']:d['url'] for d in json.loads((ROOT/'manifest.json').read_bytes())}
    if len(set(row['id'] for row in suite))!=300:
        raise ValueError('需 300 個題號')
    runs={}
    config=None
    for name in ['financial','naive','advanced','agentic']:
        folder=ROOT/'gold-runs'/f'matrix-{label}-{name}'
        if not (folder/'manifest.json').exists():
            continue
        current=json.loads((folder/'manifest.json').read_bytes())
        if current.pop('strategy')!=name or (config and current!=config):
            raise ValueError('版本不符')
        config=current
        runs[name]={}
        for row in suite:
            path=folder/(row['id']+'.json')
            if not path.exists():
                continue
            r=json.loads(path.read_bytes())
            if any(r[k]!=row[k] for k in ('id','question','category','as_of')):
                raise ValueError('題號、問題或日期不符')
            if row['category']=='earnings_call' and 'error' not in r:
                ev,=row['evidence']
                from bench_attribution import clean
                r['retrieved_quote']=any(hit(x['text'],x['metadata'],ev,urls[ev['url']]) for x in r['contexts'])
                r['quoted_in_answer']=clean(ev['quote']) in clean(r['answer'])
            runs[name][row['id']]=r
    if not runs:
        raise ValueError('尚無資料')
    shared=set.intersection(*({k for k,r in rec.items() if 'error' not in r} for rec in runs.values()))
    output=[]
    for name,rec in runs.items():
        for group,items in [('available',list(rec.values())),('paired',[rec[k] for k in sorted(shared)])]:
            result=dict(strategy=name,group=group,pending=len(suite)-len(rec),**summary(items))
            output.append(result)
            if group=='available':
                print(result)
    with (ROOT/f'matrix-{label}.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in output for k in row)))
        writer.writeheader()
        writer.writerows(output)
    return int(len(runs)!=4 or len(shared)!=300)


if __name__=='__main__':
    import sys
    raise SystemExit(main(sys.argv[1]))
