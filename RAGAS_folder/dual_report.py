"""配對只計相同請求和相同來源；引句命中不代表因果正確。"""
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from dual_models import A,B
from focused_evidence import clean


def matched(a,b):
    return bool(a and b and a.get('request_hash') and a['request_hash']==b['request_hash']
                and a.get('contexts') and a['contexts']==b['contexts'])


def summary(rows,gold):
    times=sorted(r['seconds'] for r in rows)
    if not times:
        return {'n':0}
    return dict(n=len(rows),chinese_quote=sum(r['chinese_with_quote'] for r in rows),
                reference_quote=sum(any(clean(e['quote']) in clean(r['answer'].partition('：「')[2])
                                        for e in gold[r['id']]['evidence'] if clean(e['quote'])) for r in rows),
                p50=median(times),p95=times[math.ceil(.95*len(times))-1],
                output_tokens=sum(r['output'] for r in rows),prompt_tokens=sum(r['prompt'] for r in rows),
                median_request_tps=median(r['end_to_end_tps'] for r in rows))


def report(archive):
    data=(archive.parent/'gold300.json').read_bytes()
    if hashlib.sha256(data).hexdigest()!=json.loads((archive/'manifest.json').read_bytes())['gold300.json']:
        raise ValueError('題庫已變更')
    gold={r['id']:r for r in json.loads(data) if r['category']=='earnings_call'}
    pairs=[]
    skipped={}
    for key in sorted(gold):
        pair=[]
        for model in (A,B):
            path=archive/f'{key}-{model}.json'
            row=json.loads(path.read_bytes()) if path.exists() else None
            if row and (row['id'],row['model'])!=(key,model):
                raise ValueError(str(path))
            pair.append(row)
        if matched(*pair):
            pairs.append(pair)
        else:
            skipped[key]='missing' if None in pair else 'different inputs'
    result={'paired':len(pairs),'skipped':skipped}
    for i,model in enumerate((A,B)):
        result[model]=summary([pair[i] for pair in pairs],gold)
    print(result,flush=True)
    (archive/'report.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    return int(bool(skipped) or len(pairs)!=50)


if __name__=='__main__':
    import sys
    raise SystemExit(report(Path(sys.argv[1])))
